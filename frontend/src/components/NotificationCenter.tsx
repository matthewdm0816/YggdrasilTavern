import { Bell, Check, CircleAlert } from "lucide-react";
import { useStore } from "zustand";
import { createStore } from "zustand/vanilla";
import { ActionMenu } from "./ActionMenu";
import "../styles/notifications.css";

type Notice = {
  id: number;
  message: string;
  kind: "error" | "success";
  source?: string;
  retry?: () => void;
  time: number;
  count: number;
};

export function createNotificationStore() {
  const history = createStore<Notice[]>(() => []);
  let sequence = 0;
  function notify(message: string, kind: Notice["kind"] = "error", source?: string, retry?: () => void) {
    if (!message.trim()) return;
    const notice = { id: ++sequence, message, kind, source, retry, time: Date.now(), count: 1 };
    history.setState((items) => {
      const last = items[0];
      if (last?.message === message && last.kind === kind && last.source === source) {
        return [{ ...notice, count: last.count + 1 }, ...items.slice(1)];
      }
      return [notice, ...items.slice(0, 29)];
    }, true);
  }
  return { history, notify, clear: () => history.setState([], true) };
}

export type NotificationStore = ReturnType<typeof createNotificationStore>;

export function NotificationCenter({ store }: { store: NotificationStore }) {
  const notices = useStore(store.history);
  const latest = notices[0];
  const label = notices.length ? `通知（${notices.length} 条）` : "通知";
  return <>
    <ActionMenu label={label} className="notice-trigger" panelClassName="notice-panel" icon={<>
      <Bell size={18} aria-hidden="true" />
      {latest && <span key={latest.id} aria-hidden="true" className={`notice-count ${latest.kind}`}>{notices.length}</span>}
    </>}>
      <header><strong>通知</strong>{latest && <button type="button" className="secondary-button" data-close-menu onClick={store.clear}>清空通知</button>}</header>
      {latest ? <ol>{notices.map((notice) => <li key={notice.id}>
        <div className="notice-meta">
          {notice.kind === "error" ? <CircleAlert size={14} aria-label="错误" /> : <Check size={14} aria-label="完成" />}
          <time dateTime={new Date(notice.time).toISOString()}>{new Date(notice.time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
          {notice.source && <span>{notice.source}</span>}
          {notice.count > 1 && <span>×{notice.count}</span>}
        </div>
        <p>{notice.message}</p>
        {notice.retry && <button type="button" className="secondary-button" onClick={notice.retry}>重试</button>}
      </li>)}</ol> : <p className="muted">暂无通知</p>}
    </ActionMenu>
    <span className="sr-only" role="status" aria-live="polite" aria-atomic="true">{latest && <span key={latest.id}>{latest.message}</span>}</span>
  </>;
}
