/**
 * msal.ts
 *
 * MSAL set up for the plugin, it creates the PublicClientApplication used throughout the app to authenticate with Azure AD and get
 * the delegated tokens for Graph. Public client because this is a browser only SPA with no server-side secret. It uses OAuth 2.0
 * auth code flow with PKCE.
 * Config comes from Vite env vars at build time:
 * VITE_MSAL_CLIENT_ID: Azure App Registration client ID
 * VITE_MSAL_AUTHORITY: Azure AD authority URL, defaults to /common
 * VITE_MSAL_REDIRECT_URI: redirect URI registered in the App Registration
 */

import { PublicClientApplication } from "@azure/msal-browser";


// set these in .env.local
const clientId = import.meta.env.VITE_MSAL_CLIENT_ID as string;
const authority = (import.meta.env.VITE_MSAL_AUTHORITY as string) || "https://login.microsoftonline.com/common";
const redirectUri = import.meta.env.VITE_MSAL_REDIRECT_URI as string;

/** Scopes requested at sign-in. User.Read to identify the user, Mail.Read to access their mailbox.
 *  Both delegated, so only the signed-in user's own data is accessible. */
export const graphScopes = ["User.Read", "Mail.Read"];

/**
 * Singleton MSAL instance shared across the whole app, multiple instances cause cache inconsistencies and duplicate
 * sign-in prompts. localStorage cache means the user stays signed in across refreshes.
 */
export const msalInstance = new PublicClientApplication({
  auth: { clientId, authority, redirectUri },
  cache: { cacheLocation: "localStorage", storeAuthStateInCookie: false },
});

// MSAL v3+ needs an explicit initialize() call before anything else so it can
// process redirect responses in the URL on page load. Cached so it only runs once.
let _initPromise: Promise<void> | null = null;

/** Call and await this before any MSAL API. Safe to call multiple times. */
export function ensure_msal_initialized(): Promise<void> {
  if (!_initPromise) {
    _initPromise = msalInstance.initialize();
  }
  return _initPromise;
}