import { useQuery } from "@tanstack/react-query";
import { api, type Job } from "../api";
import JobTable from "../components/JobTable";
import { SkeletonRows } from "../components/Spinner";
import { useTenantId } from "../workspace";

export default function Jobs() {
  const tenantId = useTenantId();
  const q = useQuery({
    queryKey: ["jobs", tenantId],
    queryFn: () => api<{ jobs: Job[] }>(`/api/tenants/${tenantId}/jobs`),
    refetchInterval: 5000,
  });
  return (
    <>
      <h1>Processing</h1>
      <p className="muted">Background processing steps for this workspace. Updates every few seconds.</p>
      {q.isPending && <SkeletonRows label="Loading jobs" />}
      {q.isError && <p className="error">{q.error.message}</p>}
      {q.data && <JobTable jobs={q.data.jobs} />}
    </>
  );
}
