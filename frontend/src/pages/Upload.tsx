import { Link } from "react-router-dom";
import { Dropzone } from "../components/UploadFlow";
import { PageHeader, Tick, type Tone } from "../components/ui";
import { workspacePath } from "../links";
import { useTenantId, useWorkspaceSlug } from "../workspace";
import { STEP } from "../steps";

const NEXT: { tone: Tone; t: string; s: string }[] = [
  { tone: "processing", t: "Confirm details", s: "Company, year, period and type are read from the PDF. You check them." },
  { tone: "verify", t: STEP.verify.title, s: "Every figure is traced to its page; totals and tables are cross-checked." },
  { tone: "design", t: STEP.design.title, s: "Your brand from the PDF, or another look. Figures never change." },
  { tone: "review", t: STEP.review.title, s: "The web page beside the PDF, page by page." },
  { tone: "publish", t: STEP.publish.title, s: "Live as fast, crawlable HTML on your domain." },
];

export default function Upload() {
  const tenantId = useTenantId();
  const ws = useWorkspaceSlug();
  return (
    <div className="upload-page">
      <PageHeader crumbs={<><Link to={workspacePath(ws)}>Reports</Link><span>New report</span></>}
        title="Upload a report" subtitle="Drop the PDF below. We'll read its details, you confirm them, and processing starts." />
      <div className="upload-split">
        <div data-tour="upload"><Dropzone tenantId={tenantId!} /></div>
        <aside className="next-card" aria-labelledby="next-h">
          <p className="folio-eyebrow" id="next-h">What happens next</p>
          <ol className="next-list">
            {NEXT.map((n, i) => (
              <li key={n.t} className={`tone-${n.tone}`}>
                <span className="nl-n" aria-hidden>{i === 0 ? <Tick size={14} /> : i}</span>
                <div><b>{n.t}</b><span>{n.s}</span></div>
              </li>
            ))}
          </ol>
          <p className="next-foot">Nothing goes live until you approve it.</p>
        </aside>
      </div>
    </div>
  );
}
