/**
 * `lib/dispatch.ts` 与 `vercel.json` 的测试（`npm test`，Node 内置 `node:test`）。
 *
 * 覆盖 docs/add-vercel-schedule-trigger.md §3.4 状态码表的每一行，外加两条接线断言：
 * `vercel.json` 的每条 path 都落在白名单里；白名单里的每个文件都存在且声明了 `workflow_dispatch`。
 * 时刻表本身（落点 vs 闸门）在 Python 侧测：`pipeline/tests/test_vercel_schedules.py`。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { dispatch, parseRepo, REF, WORKFLOWS, type DispatchEnv } from "./dispatch.ts";

const SECRET = "s3cret-s3cret-s3cret";
const ENV: DispatchEnv = {
  cronSecret: SECRET,
  githubToken: "ghp_test",
  repoUrl: "https://github.com/sudoghut/markme",
};

type Call = { url: string; init: RequestInit };

/** 记下每次调用、按给定状态码回应的假 fetch。 */
function fakeFetch(status: number | Error): { calls: Call[]; fn: (u: string, i: RequestInit) => Promise<Response> } {
  const calls: Call[] = [];
  return {
    calls,
    fn: async (url, init) => {
      calls.push({ url, init });
      if (status instanceof Error) throw status;
      return new Response(status === 204 ? null : JSON.stringify({ message: "nope", token: "LEAK" }), { status });
    },
  };
}

const auth = `Bearer ${SECRET}`;

describe("鉴权（§3.4 前两行）", () => {
  test("没配 CRON_SECRET → 503，且不调 GitHub", async () => {
    const f = fakeFetch(204);
    const r = await dispatch("daily", auth, { ...ENV, cronSecret: undefined }, f.fn);
    assert.equal(r.status, 503);
    assert.equal(f.calls.length, 0);
  });

  test("CRON_SECRET 为空串也算没配（否则 `Bearer ` 就能触发）", async () => {
    const f = fakeFetch(204);
    const r = await dispatch("daily", "Bearer ", { ...ENV, cronSecret: "" }, f.fn);
    assert.equal(r.status, 503);
    assert.equal(f.calls.length, 0);
  });

  test("CRON_SECRET 短于 16 字符视同没配 → 503", async () => {
    const f = fakeFetch(204);
    const r = await dispatch("daily", "Bearer short", { ...ENV, cronSecret: "short" }, f.fn);
    assert.equal(r.status, 503);
    assert.equal(f.calls.length, 0);
  });

  for (const [name, header] of [
    ["缺 header", null],
    ["secret 错", "Bearer wrong-wrong-wrong-wrong"],
    ["少了 Bearer 前缀", SECRET],
    ["多一个字符", `${auth}x`],
  ] as const) {
    test(`${name} → 401，且不调 GitHub`, async () => {
      const f = fakeFetch(204);
      const r = await dispatch("daily", header, ENV, f.fn);
      assert.equal(r.status, 401);
      assert.equal(f.calls.length, 0);
    });
  }

  test("鉴权先于其他配置：未鉴权的请求看不到「哪项没配」", async () => {
    const f = fakeFetch(204);
    const r = await dispatch("nope", null, { ...ENV, githubToken: undefined }, f.fn);
    assert.equal(r.status, 401);
  });
});

describe("白名单（§3.4 第 3 行）", () => {
  for (const wf of ["backfill", "backfill.yml", "daily.yml", "../daily", "toString", "__proto__", "constructor", ""]) {
    test(`${JSON.stringify(wf)} → 404，且不调 GitHub`, async () => {
      const f = fakeFetch(204);
      const r = await dispatch(wf, auth, ENV, f.fn);
      assert.equal(r.status, 404);
      assert.equal(f.calls.length, 0);
    });
  }

  test("白名单就是 daily 与 distribution 两项", () => {
    assert.deepEqual({ ...WORKFLOWS }, { daily: "daily.yml", distribution: "distribution.yml" });
  });
});

describe("配置（§3.4 第 4 行）", () => {
  test("没配 GITHUB_DISPATCH_TOKEN → 503，且不调 GitHub", async () => {
    const f = fakeFetch(204);
    const r = await dispatch("daily", auth, { ...ENV, githubToken: undefined }, f.fn);
    assert.equal(r.status, 503);
    assert.equal(f.calls.length, 0);
  });

  test("repo_url 解析不出 → 503，不猜", async () => {
    const f = fakeFetch(204);
    const r = await dispatch("daily", auth, { ...ENV, repoUrl: "https://gitlab.com/a/b" }, f.fn);
    assert.equal(r.status, 503);
    assert.equal(f.calls.length, 0);
  });

  test("parseRepo", () => {
    assert.deepEqual(parseRepo("https://github.com/sudoghut/markme"), { owner: "sudoghut", repo: "markme" });
    assert.deepEqual(parseRepo("https://github.com/sudoghut/markme/"), { owner: "sudoghut", repo: "markme" });
    assert.deepEqual(parseRepo("https://github.com/sudoghut/markme.git"), { owner: "sudoghut", repo: "markme" });
    for (const bad of [undefined, "", "http://github.com/a/b", "https://github.com/a", "https://github.com/a/b/c", "https://evil.com/github.com/a/b", "https://github.com/a/..", "https://github.com/a/."]) {
      assert.equal(parseRepo(bad), null, String(bad));
    }
  });
});

describe("调 GitHub（§3.4 后两行）", () => {
  for (const [wf, file] of Object.entries(WORKFLOWS)) {
    test(`${wf}：请求的 URL / method / headers / body`, async () => {
      const f = fakeFetch(204);
      const r = await dispatch(wf, auth, ENV, f.fn);
      assert.deepEqual(r, { status: 200, body: { ok: true, workflow: wf } });
      assert.equal(f.calls.length, 1);
      const { url, init } = f.calls[0]!;
      assert.equal(url, `https://api.github.com/repos/sudoghut/markme/actions/workflows/${file}/dispatches`);
      assert.equal(init.method, "POST");
      const h = init.headers as Record<string, string>;
      assert.equal(h.Authorization, "Bearer ghp_test");
      assert.deepEqual(h, {
        Accept: "application/vnd.github+json",
        Authorization: "Bearer ghp_test",
        "Content-Type": "application/json",
        "User-Agent": "markme-dispatch",
        "X-GitHub-Api-Version": "2022-11-28",
      });
      assert.equal(init.cache, "no-store");
      // 不传 inputs：与 cron 那一跑等价。
      assert.deepEqual(JSON.parse(String(init.body)), { ref: REF });
      assert.equal(REF, "main");
      assert.ok(init.signal, "必须带超时");
    });
  }

  test("GitHub 200（新版带 run 详情）也算成功", async () => {
    const r = await dispatch("daily", auth, ENV, fakeFetch(200).fn);
    assert.equal(r.status, 200);
  });

  for (const s of [401, 403, 404, 422, 500]) {
    test(`GitHub ${s} → 502，且不回显响应体`, async () => {
      const r = await dispatch("daily", auth, ENV, fakeFetch(s).fn);
      assert.equal(r.status, 502);
      assert.deepEqual(r.body, { ok: false, workflow: "daily", status: s });
      assert.ok(!JSON.stringify(r.body).includes("LEAK"));
    });
  }

  test("网络错误 / 超时 → 502", async () => {
    const r = await dispatch("daily", auth, ENV, fakeFetch(new DOMException("t", "TimeoutError")).fn);
    assert.equal(r.status, 502);
  });
});

describe("接线：vercel.json ↔ 白名单 ↔ workflow 文件", () => {
  const webDir = join(import.meta.dirname, "..");
  const vercel = JSON.parse(readFileSync(join(webDir, "vercel.json"), "utf8")) as {
    schedules: Record<string, { path: string; timezone: string; schedule: string }>;
  };
  const entries = Object.entries(vercel.schedules);

  test("有 schedules", () => {
    assert.ok(entries.length > 0);
  });

  for (const [name, s] of entries) {
    test(`${name} 的 path 落在白名单里，且是 POST（不写 requestMethod）`, () => {
      const m = /^\/api\/dispatch\/([^/]+)$/.exec(s.path);
      assert.ok(m, s.path);
      assert.ok(Object.hasOwn(WORKFLOWS, m[1]!), m[1]);
      assert.equal((s as Record<string, unknown>).requestMethod, undefined);
    });
  }

  for (const file of Object.values(WORKFLOWS)) {
    test(`${file} 存在且声明了 workflow_dispatch`, () => {
      const text = readFileSync(join(webDir, "..", ".github", "workflows", file), "utf8");
      assert.match(text, /^\s{2}workflow_dispatch:/m);
    });
  }
});
