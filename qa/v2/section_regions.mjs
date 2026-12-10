// A physical PDF page may continue on a second HTML chapter. Its desktop and mobile
// captures are stacked in document order; coordinates stay tied to the screenshot they describe.
import {readFileSync, writeFileSync} from "node:fs";

export async function joinSections(page, parts, file, dir) {
  if (parts.length === 1) {
    const only = parts[0];
    if (only.shot !== file) writeFileSync(dir + "/" + file, readFileSync(dir + "/" + only.shot));
    return {...only, shot:file};
  }
  const left = Math.min(...parts.map(part => part.clip.x));
  const frames = parts.map(part => ({ x: part.clip.x - left, image: readFileSync(dir + "/" + part.shot).toString("base64") }));
  const stitched = await page.evaluate(async frames => {
    const images = await Promise.all(frames.map(async frame => {
      const img = new Image(); img.src = "data:image/jpeg;base64," + frame.image; await img.decode(); return img;
    }));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(...images.map((im, i) => frames[i].x + im.width));
    const offsets = [];
    let total = 0;
    for (const image of images) { offsets.push(total); total += image.height; }
    canvas.height = Math.min(total, 7000);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "white"; ctx.fillRect(0, 0, canvas.width, canvas.height);
    images.forEach((im, i) => ctx.drawImage(im, frames[i].x, offsets[i]));
    return { image: canvas.toDataURL("image/jpeg", .9).split(",")[1], offsets, width: canvas.width, height: canvas.height, cut: total > canvas.height };
  }, frames);
  writeFileSync(dir + "/" + file, Buffer.from(stitched.image, "base64"));
  const combined = {...parts[0], shot: file, clip: {x:left, y:0}, top:0, bottom:stitched.height, left, right:left + stitched.width,
    fragments: parts.map(p => ({section:p.section, html:p.html, shot:p.shot})),
    cut: stitched.cut || parts.some(p => p.cut), anchorCount:parts.reduce((n,p)=>n+p.anchorCount,0)};
  combined.dupAnchor = combined.anchorCount > 1;
  for (const key of ["chunks","chunkCut","cuts","nodes","textRects","headings","tables","imgs","svgs","overlaps","whiteBoxes"]) combined[key] = [];
  for (const [i, part] of parts.entries()) {
    const dy = stitched.offsets[i] - part.clip.y;
    const cutOffset = combined.cuts.length;
    const nodeIds = new Map(part.nodes.map(([id], i) => [id, combined.nodes.length + i]));
    combined.chunks.push(...part.chunks);
    combined.chunkCut.push(...part.chunkCut.map(c => c < 0 ? c : c + cutOffset));
    combined.nodes.push(...part.nodes.map(([id,...rest])=>[nodeIds.get(id),...rest]));
    combined.textRects.push(...part.textRects.map(([id,x,y,w,h])=>[nodeIds.get(id),x,y+dy,w,h]));
    for (const key of ["tables","cuts","imgs","svgs","whiteBoxes"]) {
      for (const entry of part[key]) {
        const item = {...entry};
        if (item.box) item.box = {...item.box, y:item.box.y + dy};
        if (key === "cuts") item.i += cutOffset;
        combined[key].push(item);
      }
    }
    combined.headings.push(...part.headings);
    combined.overlaps.push(...part.overlaps.map(([a, b, x, y]) => [a, b, x, y + dy]));
    if (part.anchorCount && !combined.dupAnchor) {
      combined.anchorY = part.anchorY == null ? null : part.anchorY + dy;
      combined.anchorTag = part.anchorTag;
      combined.anchorInTable = part.anchorInTable;
    }
  }
  combined.hidden = parts.map(p=>p.hidden).join(" ");
  combined.text = combined.chunks.join(" ");
  combined.nRects = parts.reduce((n,p)=>n+p.nRects,0);
  return combined;
}
