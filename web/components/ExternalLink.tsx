/**
 * 站外链接（docs/add-fomc-outcome.md §4）。写法照 `RepoLink.tsx`，理由也相同：
 *
 * - **开新标签**：同页跳走会把访客推出那道口令门（§10.5），回来要重新输；
 * - 开新标签这件事进**可访问名**（`sr-only`，不是只有 `title`）：读屏用户不该在焦点
 *   已经落到新上下文之后才发现；
 * - `noreferrer`：私人部署，域名不该随点击漏出去 —— `next.config.ts` 的
 *   `Referrer-Policy: strict-origin-when-cross-origin` 默认会把 origin 带给对方。
 *
 * `hint` 写进 `sr-only`，只放可见文字里没有的东西（去哪个站、新标签），不重复 `children`。
 * `RepoLink` 有自己的图标与样式，没有改用这里；两处的 `target` / `rel` 由注释互相指着。
 */
export function ExternalLink({
  href,
  hint,
  children,
}: {
  href: string;
  hint: string;
  children: React.ReactNode;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="underline underline-offset-2 hover:text-zinc-300"
    >
      {children}
      <span className="sr-only">（{hint}）</span>
    </a>
  );
}
