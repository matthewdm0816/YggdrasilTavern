import React from "react";
import { useState } from "react";
import ReactDOM from "react-dom/client";
import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./AppShell";
import { AuthGate } from "./components/AuthGate";
import { applyFontSizeSettings } from "./components/DisplaySettings";
import { initializeTheme } from "./features/theme";
import { createNotificationStore } from "./components/NotificationCenter";
import "./styles/app.css";
import "./styles/workspace.css";
import "./styles/theme.css";
import "./styles/mobile.css";

void initializeTheme();
applyFontSizeSettings();

function AccountApplication() {
  const [notifications] = useState(createNotificationStore);
  const [client] = useState<QueryClient>(() => new QueryClient({
    queryCache: new QueryCache({ onError: (error, query) => {
      const key = query.queryKey;
      const label = query.meta?.notificationLabel;
      notifications.notify(error.message || String(error), "error", typeof label === "string" ? label : undefined,
        typeof label === "string" ? () => void client.invalidateQueries({ queryKey: key, exact: true, refetchType: "all" }) : undefined);
    } })
  }));
  return <QueryClientProvider client={client}><App notifications={notifications} /></QueryClientProvider>;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AuthGate>
      <AccountApplication />
    </AuthGate>
  </React.StrictMode>
);
