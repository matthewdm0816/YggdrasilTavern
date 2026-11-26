import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { createNotificationStore, NotificationCenter } from "./NotificationCenter";

describe("chat notifications", () => {
  it("keeps account histories separate and retains the 30 latest entries until cleared", () => {
    const first = createNotificationStore();
    const second = createNotificationStore();
    for (let i = 0; i < 32; i++) first.notify(`错误 ${i}`);
    first.notify("");
    expect(first.history.getState()).toHaveLength(30);
    expect(first.history.getState()[29].message).toBe("错误 2");
    expect(second.history.getState()).toHaveLength(0);
    first.clear();
    expect(first.history.getState()).toHaveLength(0);
  });

  it("groups consecutive identical events in the same chat and leaves the panel closed", () => {
    const store = createNotificationStore();
    store.notify("失败", "error", "会话一");
    store.notify("失败", "error", "会话一");
    store.notify("失败", "error", "会话二");
    expect(store.history.getState().map((n) => n.count)).toEqual([1, 2]);
    const html = renderToStaticMarkup(<NotificationCenter store={store} />);
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("清空通知");
  });
});
