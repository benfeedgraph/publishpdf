import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { post, type Report, type VersionDetail } from "../../api";
import { Button } from "../../components/Spinner";

/** Corrected values and "not a figure" decisions are saved at once but go onto the page together:
 *  one rebuild when the person is done going through the list, never one after each click.
 *  (Confirm correct needs no rebuild at all: it's applied straight away.) */
export default function ApplyChangesBar({ tenantId, report, version }: { tenantId: string; report: Report; version: VersionDetail }) {
  const qc = useQueryClient();
  const [err, setErr] = useState<string | null>(null);
  const apply = useMutation({
    mutationFn: () => post(`/api/tenants/${tenantId}/reports/${report.id}/versions/${version.id}/apply-changes`),
    onSuccess: async () => {
      setErr(null);
      await Promise.all([qc.invalidateQueries({ queryKey: ["version", version.id] }), qc.invalidateQueries({ queryKey: ["report", report.id] })]);
    },
    onError: (e: Error) => setErr(e.message),
  });
  if (!version.changes_pending || version.status === "processing" || version.published_at) return null;
  const takes = version.rebuild_estimate?.label.toLowerCase() ?? "a few minutes";
  return (
    <div className="callout warn apply-bar" role="status">
      <div>
        <strong>Your corrections are saved but not on the page yet.</strong>{" "}
        Go through the rest of the list first if you like, then apply them all at once. One rebuild, {takes}.
        {err && <span className="error small" role="alert" style={{ display: "block", marginTop: 4 }}>{err}</span>}
      </div>
      <Button className="primary" busy={apply.isPending} busyLabel="Applying" onClick={() => apply.mutate()}>Apply changes</Button>
    </div>
  );
}
