// What the application keeps outside its components (unsaved drafts, the address, the validation jobs of the tab) starts empty
// in every test.
import { beforeEach } from "vitest";
import { clearDrafts } from "./demo/drafts";

beforeEach(() => {
  clearDrafts();
  if (typeof window === "undefined") return;
  window.history.replaceState(null, "", window.location.pathname);
  window.sessionStorage.clear();
});
