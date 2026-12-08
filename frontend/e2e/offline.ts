// The shared test object: every browser test fails if the page asks for anything outside this machine.
import { test as base, expect } from "@playwright/test";

const LOCAL = new Set(["127.0.0.1", "localhost"]);

export const test = base.extend<{ localOnly: void }>({
  localOnly: [
    async ({ context }, use) => {
      const outside: string[] = [];
      await context.route("**/*", (route) => {
        const url = new URL(route.request().url());
        if (LOCAL.has(url.hostname)) return route.continue();
        outside.push(url.href);
        return route.abort();
      });
      await use();
      expect(outside, "requests that left this machine").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
