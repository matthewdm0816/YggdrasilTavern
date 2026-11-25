import { useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { userStorageKey } from "../lib/userStorage";

type Props = {
  contentId: string;
  title: string;
  icon: ReactNode;
  className?: string;
  headerMeta?: ReactNode;
  children: ReactNode;
};

function readPersistedState(storageKey: string, defaultExpanded: boolean) {
  if (typeof window === "undefined") return defaultExpanded;

  try {
    const storedValue = window.localStorage.getItem(userStorageKey(storageKey));
    if (storedValue === null) return defaultExpanded;
    if (storedValue === "true") return true;
    if (storedValue === "false") return false;

    console.error(
      `Invalid collapsible section state for localStorage key "${storageKey}":`,
      storedValue
    );
  } catch (error) {
    console.error(
      `Failed to read collapsible section state from localStorage key "${storageKey}":`,
      error
    );
  }

  return defaultExpanded;
}

export function useSectionExpansion(storageKey: string, defaultExpanded = false) {
  const [expanded, setExpanded] = useState(() => readPersistedState(storageKey, defaultExpanded));
  function changeExpanded(next: boolean) {
    setExpanded(next);
    if (typeof window !== "undefined") {
      try {
        window.localStorage.setItem(userStorageKey(storageKey), String(next));
      } catch (error) {
        console.error(`Failed to save collapsible section state for "${storageKey}":`, error);
      }
    }
  }
  return { expanded, changeExpanded };
}

export function CollapsibleSection({ storageKey, defaultExpanded, ...props }: Props & { storageKey: string; defaultExpanded?: boolean }) {
  const expansion = useSectionExpansion(storageKey, defaultExpanded);
  return <ControlledCollapsibleSection {...props} {...expansion} />;
}

export function ControlledCollapsibleSection({ contentId, title, icon, className = "tool-section", headerMeta,
  children, expanded, changeExpanded }: Props & ReturnType<typeof useSectionExpansion>) {
  return (
    <section className={className} data-collapsed={!expanded}>
      <button
        type="button"
        className="section-title collapsible-section-toggle"
        aria-expanded={expanded}
        aria-controls={contentId}
        onClick={() => changeExpanded(!expanded)}
      >
        {icon}
        <span className="collapsible-section-title">{title}</span>
        {headerMeta && <span className="collapsible-section-meta">{headerMeta}</span>}
        <span className="collapsible-section-chevron" aria-hidden="true">
          {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </span>
      </button>
      <div className="collapsible-section-content" id={contentId} hidden={!expanded}>
        {children}
      </div>
    </section>
  );
}
