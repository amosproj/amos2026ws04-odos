import { useSyncExternalStore } from "react";
import { Footer } from "./components/Footer";
import DemoApp from "./demo/DemoApp";
import { LEGAL_HASH } from "./demo/route";
import LegalNotices from "./legal/LegalNotices";

/** Two pages, told apart by the URL hash: "#/legal" and the workspace with its own addresses (demo/route.ts). The workspace stays mounted, so an upload or open result survives a visit to the Legal Notices. The footer is outside both pages: one footer on every screen. */
let workspaceHash = "#/"; // where the workspace was when the Legal Notices were opened
const onLegalRoute = () => window.location.hash === LEGAL_HASH;
const subscribe = (notify: () => void) => {
  const changed = (event: HashChangeEvent) => {
    if (onLegalRoute()) workspaceHash = (event.oldURL && new URL(event.oldURL).hash) || "#/";
    notify();
  };
  window.addEventListener("hashchange", changed);
  return () => window.removeEventListener("hashchange", changed);
};

export default function App() {
  const legal = useSyncExternalStore(subscribe, onLegalRoute);
  return (
    <div className="app">
      <div className="app-page" hidden={legal}><DemoApp /></div>
      {legal && <LegalNotices back={workspaceHash} />}
      <Footer />
    </div>
  );
}
