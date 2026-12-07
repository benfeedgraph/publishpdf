import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, formatDateTime, post, useTenantRole, VERSION_STATUS_LABEL, type Report, type Version, type VersionDetail } from "../../api";
import { useMe } from "../../App";
import { Button } from "../../components/Spinner";
import { STATUS_CLASS } from "./ReportPage";
import { reportPath } from "../../paths";
import { STEPS } from "../../steps";
import { useWorkspaceSlug } from "../../workspace";

export default function VersionsTab({ tenantId, report, current }: { tenantId: string; report: Report; current?: VersionDetail }) {
  const me = useMe().data;
  const { isAdmin } = useTenantRole(me, tenantId);
  const qc = useQueryClient();
  const navigate = useNavigate();
  const ws = useWorkspaceSlug();
  const { step: here } = useParams();
  // Open a version where you are (Version history is on Publish); one whose checks aren't
  // finished opens at Step 1. Without a step the page picked one itself (often Step 3).
  // The newest version's address has no ?version; an older one's names its number.
  const open = (v: Version) => {
    const step = ["processing", "failed", "validation_issues"].includes(v.status) ? "verify"
      : STEPS.find((s) => s.key === here)?.key ?? "publish";
    navigate(reportPath(ws, report, step, { version: v.id === versions[0]?.id ? undefined : v.version_no }));
    window.scrollTo(0, 0);
  };
  const [err, setErr] = useState<string | null>(null);
  const r = useQuery({ queryKey: ["report", report.id], queryFn: () => api<Report>(`/api/tenants/${tenantId}/reports/${report.id}`) });
  const done = () => Promise.all([qc.invalidateQueries({ queryKey: ["report", report.id] }), qc.invalidateQueries({ queryKey: ["reports", tenantId] })]);
  const rollback = useMutation({
    mutationFn: (vid: string) => post(`/api/tenants/${tenantId}/reports/${report.id}/rollback`, { version_id: vid }),
    onSuccess: () => { done(); }, onError: (e: Error) => setErr(e.message),
  });
  const draft = useMutation({
    mutationFn: (vid: string) => post<{ id: string }>(`/api/tenants/${tenantId}/reports/${report.id}/versions/${vid}/draft`),
    // the copy is the newest version: the report's address without ?version
    onSuccess: async () => { await done(); navigate(reportPath(ws, report, undefined, { tab: "status" })); },
    onError: (e: Error) => setErr(e.message),
  });
  const versions = r.data?.versions ?? report.versions ?? [];
  // The version on screen: when its page was last built, if that was after it was made.
  const built = current?.jobs.filter((j) => j.kind === "pipeline.render" && j.status === "succeeded" && j.finished_at)
    .map((j) => j.finished_at!).sort().at(-1);
  const lastBuilt = current && built && Date.parse(built) - Date.parse(current.created_at) > 5 * 60_000 ? built : null;
  return (
    <div className="stack">
      <p className="muted">A published version never changes. To change a page that's already live, choose <strong>Edit a copy</strong>: it makes a new version to review and publish, and the live page stays as it is until you publish the copy. Rolling back makes an earlier published version live again.</p>
      {err && <p className="error" role="alert">{err}</p>}
      <div className="table-wrap"><table>
        <thead><tr><th scope="col">Version</th><th scope="col">Status</th><th scope="col">Created</th><th scope="col">Published</th><th scope="col">Checks</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {versions.map((v) => (
            <tr key={v.id}>
              <td><button className="link" onClick={() => open(v)}>v{v.version_no}</button>{v.created_from_version_id && <div className="muted small">copied from an earlier version</div>}</td>
              <td>{v.is_live
                ? <span className="badge ok">Live</span>
                : <span className={`badge ${STATUS_CLASS[v.status]}`}>{v.status === "published" ? "Published earlier" : VERSION_STATUS_LABEL[v.status]}</span>}</td>
              <td className="nowrap small">{formatDateTime(v.created_at)}{v.id === current?.id && lastBuilt && <div className="muted">last built {formatDateTime(lastBuilt)}</div>}</td>
              <td className="nowrap small">{formatDateTime(v.published_at)}</td>
              <td className="small">{v.validation ? `${v.validation.blocking} blocking · ${v.validation.warnings} note${v.validation.warnings === 1 ? "" : "s"} (no action needed)` : "–"}</td>
              <td className="right nowrap">
                {isAdmin && v.published_at && !v.is_live && (
                  <Button className="link" disabled={rollback.isPending} busy={rollback.isPending && rollback.variables === v.id} busyLabel="Rolling back" onClick={() => confirm(`Make v${v.version_no} live again?`) && rollback.mutate(v.id)}>Roll back to this</Button>
                )}
                {isAdmin && v.schema_sha256 && v.published_at && (
                  <> {" "}<Button className="link" disabled={draft.isPending} busy={draft.isPending && draft.variables === v.id} busyLabel="Making a copy to edit" title="Make an editable copy of this version; the live page doesn't change until you publish the copy" onClick={() => draft.mutate(v.id)}>Edit a copy</Button></>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table></div>
      <p className="muted small">SHA-256 of each version's source PDF and generated files is recorded in the audit log when it's published.</p>
    </div>
  );
}
