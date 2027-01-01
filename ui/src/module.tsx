// Questioner's root component: the API connection and the .qst style scope around <App>. main.tsx renders it.
import "@fontsource-variable/inter";
import "@fontsource-variable/source-serif-4";
import "./styles.css";
import { useMemo } from "react";
import { App } from "./App";
import { ApiContext, createApi } from "./api";

export interface HubModuleProps {
  /** Base URL of this app's backend, e.g. http://127.0.0.1:51234 ("" = same origin). */
  apiBase: string;
  /** Session token the backend was started with (sent as X-Hub-Token). */
  token?: string;
  /** "light" | "dark"; follows the OS when omitted. */
  theme?: "light" | "dark";
  /** Lets the hub open another app's view, e.g. navigate("informant", "/company/09446231"). */
  navigate?: (appId: string, path: string) => void;
  /** View to open first: "home", "history", "settings", "new-space", "space:<id>", "setup:<id>", "session:<id>" or "interviews" / "interviews:<role id>". */
  initialView?: string;
}

export function QuestionerModule({ apiBase, token, theme, navigate, initialView }: HubModuleProps) {
  const api = useMemo(() => createApi(apiBase, token), [apiBase, token]);
  return (
    <ApiContext.Provider value={api}>
      {/* All styles are scoped under .qst. */}
      <div className="qst" data-theme={theme}>
        <App navigate={navigate} initialView={initialView} />
      </div>
    </ApiContext.Provider>
  );
}
