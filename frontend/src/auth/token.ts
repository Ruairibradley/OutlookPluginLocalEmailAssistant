/**
 * token.ts
 *
 * The token acquisition and account management, it sits on top of msal.ts and exposes the four auth operations the app needs:
 * silent token acquisition, interactive sign-in, current user identity, and sign-out. On load, try_get_access_token_silent() runs first.
 * If there is a cached token the user is signed in without a prompt, if it fails the app shows a sign-in button. sign_in_interactive() always
 * forces account selection so the user cant end up signed into the wrong account silently.
 *
 * MSAL can cache multiple accounts if the user has signed into more than one Microsoft account in the same browser.
 * pick_account() handles this with a preference order: active account first, then last-used from localStorage,
 * then first cached account as a fallback.
 */

import { InteractionRequiredAuthError, AccountInfo } from "@azure/msal-browser";
import { ensure_msal_initialized, msalInstance, graphScopes } from "./msal";


const LAST_USER_KEY = "msal_last_user";


// three small helpers to track which account was last used across page loads,
// because MSAL can have multiple cached accounts with no way to know
// which one the user actually wants without prompting them every time

function set_last_user(username: string | undefined) {
  if (!username) return;
  try {
    localStorage.setItem(LAST_USER_KEY, username);
  } catch {
    // non-fatal, worst case they pick their account again
  }
}

function get_last_user(): string | null {
  try {
    return localStorage.getItem(LAST_USER_KEY);
  } catch {
    return null;
  }
}

function clear_last_user() {
  try {
    localStorage.removeItem(LAST_USER_KEY);
  } catch {
    // ignore
  }
}


/**
 * Pick the best account from the MSAL cache without prompting.
 * Preference: active account > last used (from localStorage) > first cached.
 */
function pick_account(accounts: AccountInfo[]): AccountInfo | null {
  if (!accounts.length) return null;

  const active = msalInstance.getActiveAccount();
  if (active) return active;

  const last = get_last_user();
  if (last) {
    const match = accounts.find(
      (a) => a.username?.toLowerCase() === last.toLowerCase()
    );
    if (match) return match;
  }

  return accounts[0];
}


/**
 * Open a sign-in popup and return a fresh access token.
 * Forces account selection so the user always picks explicitly, avoids
 * MSAL silently using a cached account that isn't the right one for this add-in.
 */
export async function sign_in_interactive(): Promise<string> {
  await ensure_msal_initialized();

  const loginRes = await msalInstance.loginPopup({
    scopes: graphScopes,
    prompt: "select_account",
  });

  if (loginRes.account) {
    msalInstance.setActiveAccount(loginRes.account);
    set_last_user(loginRes.account.username);
  }

  // get the actual token now that the account is established
  const tokenRes = await msalInstance.acquireTokenSilent({
    account: loginRes.account!,
    scopes: graphScopes,
  });

  return tokenRes.accessToken;
}


/**
 * Try to get a token silently from the MSAL cache. Returns null if interaction
 * is required so the caller can decide whether to show a sign-in prompt.
 */
export async function try_get_access_token_silent(): Promise<string | null> {
  await ensure_msal_initialized();

  const accounts = msalInstance.getAllAccounts();
  const account = pick_account(accounts);
  if (!account) return null;

  try {
    const silent = await msalInstance.acquireTokenSilent({ account, scopes: graphScopes });

    // keep active account and last-user in sync
    msalInstance.setActiveAccount(account);
    set_last_user(account.username);

    return silent.accessToken;
  } catch (e: any) {
    // token expired and can't be refreshed without interaction, caller handles this
    if (e instanceof InteractionRequiredAuthError) return null;
    throw e;
  }
}


export type SignedInUser = {
  username?: string;
  name?: string;
};

/** Returns the signed-in user's display identity, or null if no account is cached. */
export async function get_signed_in_user(): Promise<SignedInUser | null> {
  await ensure_msal_initialized();

  const accounts = msalInstance.getAllAccounts();
  const account = pick_account(accounts);
  if (!account) return null;

  msalInstance.setActiveAccount(account);
  return { username: account.username, name: account.name };
}


/**
 * Sign out and clear all local auth state. Clears the last-user marker even
 * if no account is found so the next session always starts completely fresh.
 */
export async function sign_out(): Promise<void> {
  await ensure_msal_initialized();

  const accounts = msalInstance.getAllAccounts();
  const account = pick_account(accounts);

  clear_last_user();

  if (!account) return;
  await msalInstance.logoutPopup({ account });
}