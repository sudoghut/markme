/**
 * 准时触发 GitHub workflow（docs/add-vercel-schedule-trigger.md，M22）。
 *
 * GitHub Actions 的 `schedule` 实测迟到 5–10 小时（同文档 §1），收盘后的临时结果
 * 因此整晚出不来。Vercel Schedules 按美东时间 POST `/api/dispatch/<workflow>`，
 * 这里验过 `CRON_SECRET` 之后调 GitHub 的 `workflow_dispatch`。
 *
 * **全部判断都在这个文件里，且不碰全局状态**：环境变量与 `fetch` 由参数传入，
 * route 只是薄壳。于是 §3.4 那张状态码表能逐行被 `dispatch.test.ts` 断言。
 */

/**
 * 能被触发的 workflow：**写死的白名单**，不接受任意文件名。
 *
 * 路径里的 `<workflow>` 只是这张表的键。接受任意文件名等于让持有 `CRON_SECRET`
 * 的人能触发仓库里的任何 workflow（含 backfill）。
 */
export const WORKFLOWS: Readonly<Record<string, string>> = Object.freeze({
  daily: "daily.yml",
  distribution: "distribution.yml",
});

/** 只有合进 `main` 的代码才配拿写库凭证（create-project.md §8.3）。 */
export const REF = "main";

/** GitHub API 的超时。Vercel 不重试，挂住只会白白耗函数时长。 */
export const TIMEOUT_MS = 10_000;

/** Vercel 对 `CRON_SECRET` 的下限（文档：至少 16 个字符）。 */
export const MIN_SECRET_LENGTH = 16;

export type DispatchEnv = {
  cronSecret: string | undefined;
  githubToken: string | undefined;
  /** `config/app.yaml` 的 `site.repo_url`。 */
  repoUrl: string | undefined;
};

export type DispatchResult = { status: number; body: Record<string, unknown> };

type Fetch = (input: string, init: RequestInit) => Promise<Response>;

/** 恒定时间比较（同 middleware.ts 的理由：成本为零，且不留一段会被抄走的坏范例）。 */
export function safeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/**
 * `https://github.com/<owner>/<repo>` → `{owner, repo}`。解析不出就返回 null —— **不猜**。
 * 只认 github.com 的 https 地址，末尾的 `/` 与 `.git` 容忍。
 */
export function parseRepo(url: string | undefined): { owner: string; repo: string } | null {
  if (!url) return null;
  const m = /^https:\/\/github\.com\/([A-Za-z0-9-]+)\/([A-Za-z0-9._-]+?)(?:\.git)?\/?$/.exec(url.trim());
  // 只由点组成的名字（`.` / `..`）会把请求路径变成 `/repos/<owner>/../…`。
  if (!m || !m[1] || !m[2] || /^\.+$/.test(m[2])) return null;
  return { owner: m[1], repo: m[2] };
}

/**
 * 处理一次触发。顺序有讲究：**先鉴权、再看其他配置**，
 * 未经鉴权的请求只能看到 401 / 503（没配 secret），看不到哪项配置缺了。
 */
export async function dispatch(
  workflow: string,
  authorization: string | null,
  env: DispatchEnv,
  fetchImpl: Fetch,
): Promise<DispatchResult> {
  // 没有 secret 就没有任何人能触发（fail closed）。Vercel 要求 ≥16 字符，更短的视同没配。
  if (!env.cronSecret || env.cronSecret.length < MIN_SECRET_LENGTH) return { status: 503, body: { ok: false, error: "not_configured" } };
  if (!authorization || !safeEqual(authorization, `Bearer ${env.cronSecret}`)) {
    return { status: 401, body: { ok: false } };
  }

  // `Object.hasOwn`：`toString` / `__proto__` 这类原型链上的键不算白名单。
  const file = Object.hasOwn(WORKFLOWS, workflow) ? WORKFLOWS[workflow] : undefined;
  if (!file) return { status: 404, body: { ok: false, error: "unknown_workflow" } };

  const repo = parseRepo(env.repoUrl);
  if (!env.githubToken || !repo) {
    return { status: 503, body: { ok: false, error: "not_configured" } };
  }

  const url = `https://api.github.com/repos/${repo.owner}/${repo.repo}/actions/workflows/${file}/dispatches`;
  let res: Response;
  try {
    res = await fetchImpl(url, {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${env.githubToken}`,
        "Content-Type": "application/json",
        "User-Agent": "markme-dispatch",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      // 不传 inputs：daily 的 force=false、distribution 的 date="" —— 与 cron 那一跑等价。
      body: JSON.stringify({ ref: REF }),
      signal: AbortSignal.timeout(TIMEOUT_MS),
      cache: "no-store",
    });
  } catch (e) {
    // 只记错误类型，不记消息体 —— 消息里理论上可能带请求细节。
    console.error(`[dispatch] ${workflow}: GitHub 请求失败（${e instanceof Error ? e.name : "unknown"}）`);
    return { status: 502, body: { ok: false, workflow, status: null } };
  }
  if (res.status < 200 || res.status >= 300) {
    // **不回显 GitHub 的响应体与 header**：状态码足够定位（401 = token 失效/过期，
    // 403 = 权限不够，404 = 仓库或文件不对，422 = ref/inputs 不对）。
    console.error(`[dispatch] ${workflow}: GitHub 返回 ${res.status}`);
    return { status: 502, body: { ok: false, workflow, status: res.status } };
  }
  return { status: 200, body: { ok: true, workflow } };
}
