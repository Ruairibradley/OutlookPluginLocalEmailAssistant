/**
 * office-init.ts
 *
 * Office.js helper for initalisation. Office needs code touching the host to wait for onReady() so this wraps that into
 * single awaitable call that can be re-used without repeating Office check.
 * If Office isnt defined at all it just returns immediately so the app will boot normally.
 */

// Office.js comes in via script tag in the manifest, not npm, so there's no
// module to import. This declare just tells TypeScript it might exist at runtime.
declare const Office: any;


/** Resolves when the Office host is ready, or immediately if Office isn't present. */
export async function officeReady(): Promise<void> {
  if (typeof Office === "undefined") return;

  await new Promise<void>((resolve) => {
    Office.onReady(() => resolve());
  });
}