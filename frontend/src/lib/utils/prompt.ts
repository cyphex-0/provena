/** Matches at least one Unicode letter or number (supports pure Bengali, English, and mixed text). */
const MEANINGFUL_CHAR_RE = /\p{L}|\p{N}/u;

export const INVALID_PROMPT_MESSAGE = "Please enter a clear question about your documents.";

export interface PromptValidationOptions {
  maxChars?: number;
}

export type PromptValidationResult =
  { ok: true; value: string } | { ok: false; errorCode: "VALIDATION_ERROR"; message: string };

export function validatePrompt(
  raw: string,
  options: PromptValidationOptions = {},
): PromptValidationResult {
  const normalized = raw.normalize("NFC").trim();
  if (!normalized || !MEANINGFUL_CHAR_RE.test(normalized)) {
    return {
      ok: false,
      errorCode: "VALIDATION_ERROR",
      message: INVALID_PROMPT_MESSAGE,
    };
  }

  if (options.maxChars !== undefined && normalized.length > options.maxChars) {
    return {
      ok: false,
      errorCode: "VALIDATION_ERROR",
      message: `Please shorten your question to at most ${options.maxChars} characters.`,
    };
  }

  return { ok: true, value: normalized };
}

export function isValidPrompt(raw: string, options?: PromptValidationOptions): boolean {
  return validatePrompt(raw, options).ok;
}
