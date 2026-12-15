"use strict";

const workbenchSessionKey = "pathology-workbench-bearer";

function readWorkbenchSession() {
  try {
    const session = JSON.parse(sessionStorage.getItem(workbenchSessionKey));
    return session?.token_type === "bearer" && session.access_token && session.refresh_token ? session : null;
  } catch {
    return null;
  }
}

function saveWorkbenchSession(session) {
  try {
    if (session) sessionStorage.setItem(workbenchSessionKey, JSON.stringify(session));
    else sessionStorage.removeItem(workbenchSessionKey);
  } catch {
    // An individual portal can still use an in-memory session.
  }
}
