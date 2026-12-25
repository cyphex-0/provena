import { z } from "zod";

/**
 * Disables Zod v4's `$ZodObjectJIT` capability probe (`new Function("")`) so strict
 * nonce-locked CSP (`script-src` without `'unsafe-eval'`) reports zero
 * `securitypolicyviolation` events in production.
 */
z.config({ jitless: true });

export { z };
