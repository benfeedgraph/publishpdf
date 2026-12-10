// Exercise the entire gallery capture against local HTML served in the product's chapter structure.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {mkdtemp, mkdir, readFile, rm, writeFile} from "node:fs/promises";
import {createServer} from "node:http";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {fileURLToPath} from "node:url";
import test from "node:test";

test("a page continued across chapters gets its own text, screenshot and one true anchor", async () => {
  const sections = [
    {id:"a", pages:[1,2], body:'<p id="p1">Neighbor 101</p><figure><svg width="150" height="90"><rect width="100" height="70" /></svg>'+
      '<details><summary>Values</summary><table><tbody><tr><td>India</td><td>X</td></tr><tr><td>China</td><td>4X</td></tr></tbody></table></details></figure>'+
      '<p id="p2">Opening 202</p>' },
    {id:"b", pages:[2,3], heading:"Continued 203", body:
      '<p>Second part 204</p><aside data-nocheck="">Chrome 666</aside><footer>Footer 777</footer>' +
      '<table><tbody data-page="8"><tr><td>Wrong source 398</td></tr></tbody></table><p id="p3">Neighbor 303</p><table><tbody data-page="3"><tr><td>304</td></tr></tbody></table>'},
    {id:"c", pages:[4], body:'<p>Without canonical link</p>'},
    {id:"d", pages:[4,5], body:'<p>Still without canonical link</p><p id="p5">First duplicate link</p>'},
    {id:"e", pages:[5], body:'<p id="p5">Second duplicate link</p>'},
  ];
  const server = createServer((req, res) => {
    const section = sections.find(s => req.url === "/" + s.id) || sections[0];
    const header = section.heading ? '<p class="v2-pm" data-nocheck="page">Page 2</p><h1 class="web-sec-title">' + section.heading + '</h1>' : '';
    res.writeHead(200, {"Content-Type":"text/html"});
    res.end('<main><p data-nocheck="">Shell 888</p>' + header + '<section data-section="' + section.id +
      '" data-pages="' + section.pages.join(" ") + '">' + section.body + '</section><footer>Footer 999</footer></main>');
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const dir = await mkdtemp(join(tmpdir(), "pp-regions-"));
  try {
    const api = "http://127.0.0.1:" + server.address().port;
    await mkdir(join(dir, "pdf"));
    await writeFile(join(dir, "pdf/facts.json"), JSON.stringify({pages:Array(5).fill({})}));
    await writeFile(join(dir, "schema.json"), JSON.stringify({sections}));
    const pages = sections.map(s => ({path:s.id,file:s.id})).concat([{path:"", file:"root"}]);
    await writeFile(join(dir, "run.json"), JSON.stringify({api, token:"fixture", pdf_name:"fixture.pdf", preview_root:"", preview_pages:pages}));
    const capture = spawn(process.execPath, [fileURLToPath(new URL("shoot.mjs", import.meta.url)), dir, "--mobile", "2"]);
    let error = "";
    capture.stderr.on("data", chunk => { error += chunk; });
    const [code] = await once(capture, "close");
    assert.equal(code, 0, error);
    const dom = JSON.parse(await readFile(join(dir, "dom.json")));
    assert.deepEqual(dom.pages["1"].cuts[0].tableMultipliers, ["X","4X"]);
    const p = dom.pages["2"];
    assert.equal(p.text, "Opening 202 Continued 203 Second part 204");
    assert.deepEqual(p.fragments.map(f=>f.section), ["a","b"]);
    assert.equal(p.anchorCount, 1);
    assert.equal(p.dupAnchor, false);
    assert.deepEqual(dom.htmlPages.filter(h=>h.path).flatMap(h=>h.anchors), [1,2,3,5,5]);
    assert.equal(dom.pages["4"].anchorCount, 0);
    assert.equal(dom.pages["5"].dupAnchor, true);
    assert.equal(dom.pages["3"].tables[0].cells[0][0], "304");
    for (const file of [p.shot, p.mobile.shot, ...p.fragments.map(f=>f.shot)]) assert.ok((await readFile(join(dir,file))).length > 100);
    assert.equal(new Set(p.nodes.map(n=>n[0])).size, p.nodes.length);
    const ys = new Map(p.nodes.map(([id,text])=>[text,p.textRects.find(r=>r[0]===id)[2]]));
    assert.ok(ys.get("Continued 203") > ys.get("Opening 202"));
  } finally {
    server.close();
    await rm(dir, {recursive:true, force:true});
  }
});
