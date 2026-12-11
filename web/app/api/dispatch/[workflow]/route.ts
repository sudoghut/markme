/**
 * Vercel Schedules → GitHub `workflow_dispatch`（docs/add-vercel-schedule-trigger.md §3.4，M22）。
 *
 * 薄壳：全部判断在 `lib/dispatch.ts`。**自带 `CRON_SECRET` 鉴权，不依赖 cookie** ——
 * middleware 的 matcher 排除了 `/api/*`；若不排除，这里会被 307 到 `/login`，
 * 而 Vercel 不跟随跳转，于是每一次触发都静默落空。
 *
 * 只导出 `POST`（Schedules 的默认方法）；其他方法由 Next 回 405。
 */
import { NextResponse } from "next/server";
import { app } from "@/lib/config";
import { dispatch } from "@/lib/dispatch";

export const dynamic = "force-dynamic";

export async function POST(req: Request, ctx: { params: Promise<{ workflow: string }> }) {
  const { workflow } = await ctx.params;
  const result = await dispatch(
    workflow,
    req.headers.get("authorization"),
    {
      cronSecret: process.env.CRON_SECRET,
      githubToken: process.env.GITHUB_DISPATCH_TOKEN,
      repoUrl: app.site.repo_url,
    },
    fetch,
  );
  return NextResponse.json(result.body, { status: result.status });
}
