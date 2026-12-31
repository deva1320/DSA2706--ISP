export const QR_PAYLOAD_VERSION = 1;
export const SECUREPAY_DEEPLINK_VERSION = '1';
export const SECUREPAY_SCAN_PATH = '/customer/scan';
export const MAX_QR_RAW_BYTES = 4096;
export const MAX_QR_DEEPLINK_BYTES = 6144;

export const ALLOWED_ENVELOPE_KEYS = new Set(['p', 's']);
export const ALLOWED_PAYLOAD_KEYS = new Set([
  'ver',
  'rid',
  'mid',
  'amt',
  'cur',
  'iat',
  'exp',
  'non',
  'kid',
  'desc',
]);

const DEFAULT_DEV_ORIGINS =
  import.meta.env?.PROD && import.meta.env?.MODE !== 'test'
    ? []
    : ['http://localhost:5173', 'http://127.0.0.1:5173'];
const utf8Encoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;

function utf8ByteLength(value) {
  if (utf8Encoder) {
    return utf8Encoder.encode(value).length;
  }
  return value.length;
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

export function getConfiguredPublicAppOrigin() {
  const configured = String(import.meta.env?.VITE_PUBLIC_APP_URL || '').trim();
  if (configured) {
    try {
      const parsed = new URL(configured);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        return parsed.origin;
      }
    } catch {
      // Fall through to browser origin if VITE_PUBLIC_APP_URL is invalid.
    }
  }

  if (typeof window !== 'undefined' && window.location?.origin) {
    try {
      const parsed = new URL(window.location.origin);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        return parsed.origin;
      }
    } catch {
      // Fall through to default local origin.
    }
  }

  return DEFAULT_DEV_ORIGINS[0];
}

export function isLocalhostOrigin(urlOrOrigin) {
  try {
    const parsed = new URL(urlOrOrigin);
    return parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1';
  } catch {
    return false;
  }
}

export function getAllowedDeepLinkOrigins(extraOrigins = []) {
  const origins = new Set(DEFAULT_DEV_ORIGINS);
  const configured = String(import.meta.env?.VITE_PUBLIC_APP_URL || '').trim();
  if (configured) {
    try {
      const parsed = new URL(configured);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        origins.add(parsed.origin);
      }
    } catch {
      // Ignore malformed env origin.
    }
  }

  if (typeof window !== 'undefined' && window.location?.origin) {
    try {
      const parsed = new URL(window.location.origin);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        origins.add(parsed.origin);
      }
    } catch {
      // Ignore non-HTTP origins such as opaque test origins.
    }
  }

  for (const candidate of extraOrigins || []) {
    try {
      const parsed = new URL(String(candidate));
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        origins.add(parsed.origin);
      }
    } catch {
      // Ignore invalid entries.
    }
  }

  return origins;
}

/**
 * Build a SecurePay deep-link URL wrapping a backend-signed QR token.
 * Deep links serve strictly as transport; ECDSA verification always happens on the backend.
 */
export function buildSecurePayDeepLink(qrToken, options = {}) {
  if (typeof qrToken !== 'string' || !qrToken.trim()) {
    throw new Error('A non-empty signed QR token is required to build a deep link.');
  }
  const trimmed = qrToken.trim();
  if (utf8ByteLength(trimmed) > MAX_QR_RAW_BYTES) {
    throw new Error('Signed QR token exceeds maximum allowed size.');
  }

  const baseOrigin = (options.baseOrigin || getConfiguredPublicAppOrigin()).replace(/\/+$/, '');
  const params = new URLSearchParams();
  params.set('v', SECUREPAY_DEEPLINK_VERSION);
  params.set('qr', trimmed);
  return `${baseOrigin}${SECUREPAY_SCAN_PATH}?${params.toString()}`;
}

function validateExtractedEnvelope(candidateJson, sourceFormat) {
  if (typeof candidateJson !== 'string' || !candidateJson.trim()) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR content is empty or invalid.',
    };
  }

  const normalized = candidateJson.trim();
  if (utf8ByteLength(normalized) > MAX_QR_RAW_BYTES) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR payload exceeds the maximum permitted size.',
    };
  }

  if (!normalized.startsWith('{') || !normalized.endsWith('}')) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'Extracted QR data is not a valid SecurePay signed JSON envelope.',
    };
  }

  let envelope;
  try {
    envelope = JSON.parse(normalized);
  } catch {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR content is not valid JSON.',
    };
  }

  if (!isPlainObject(envelope)) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR envelope must be a JSON object.',
    };
  }

  const envelopeKeys = Object.keys(envelope);
  if (
    envelopeKeys.length !== ALLOWED_ENVELOPE_KEYS.size ||
    !envelopeKeys.every((key) => ALLOWED_ENVELOPE_KEYS.has(key))
  ) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR envelope must contain only signed payload ("p") and signature ("s").',
    };
  }

  const sig = envelope.s;
  if (
    typeof sig !== 'string' ||
    !sig.trim() ||
    sig.length > 512 ||
    !/^[A-Za-z0-9_-]+={0,2}$/.test(sig)
  ) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR signature envelope field is malformed or missing.',
    };
  }

  const payload = envelope.p;
  if (!isPlainObject(payload)) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR payload ("p") must be a JSON object.',
    };
  }

  for (const key of Object.keys(payload)) {
    if (!ALLOWED_PAYLOAD_KEYS.has(key)) {
      return {
        ok: false,
        code: 'MALFORMED_QR',
        sourceFormat,
        message: 'QR payload contains unexpected fields.',
      };
    }
  }

  if (!Object.prototype.hasOwnProperty.call(payload, 'ver') || !Number.isInteger(payload.ver)) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR payload is missing a valid version field.',
    };
  }

  if (payload.ver !== QR_PAYLOAD_VERSION) {
    return {
      ok: false,
      code: 'UNSUPPORTED_VERSION',
      sourceFormat,
      message: `Unsupported QR payload version '${payload.ver}'.`,
    };
  }

  // Validate present scalar types without modifying canonical payload bytes or asserting signature trust.
  for (const strKey of ['rid', 'mid', 'non', 'kid', 'cur', 'desc']) {
    if (
      Object.prototype.hasOwnProperty.call(payload, strKey) &&
      typeof payload[strKey] !== 'string'
    ) {
      return {
        ok: false,
        code: 'MALFORMED_QR',
        sourceFormat,
        message: `QR payload field '${strKey}' must be a string.`,
      };
    }
  }

  for (const intKey of ['amt', 'iat', 'exp']) {
    if (
      Object.prototype.hasOwnProperty.call(payload, intKey) &&
      !Number.isSafeInteger(payload[intKey])
    ) {
      return {
        ok: false,
        code: 'MALFORMED_QR',
        sourceFormat,
        message: `QR payload field '${intKey}' must be an integer.`,
      };
    }
  }

  if (
    Object.prototype.hasOwnProperty.call(payload, 'amt') &&
    payload.amt <= 0
  ) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR payment amount must be positive.',
    };
  }

  if (
    Object.prototype.hasOwnProperty.call(payload, 'iat') &&
    Object.prototype.hasOwnProperty.call(payload, 'exp') &&
    payload.exp <= payload.iat
  ) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat,
      message: 'QR expiry timestamp must be after issued timestamp.',
    };
  }

  return {
    ok: true,
    format: sourceFormat,
    rawQrData: normalized,
    envelope,
  };
}

/**
 * Extract and validate a SecurePay QR payload from route searchParams without double-decoding.
 */
export function parseSecurePaySearchParams(searchParams) {
  if (!searchParams) {
    return null;
  }
  const hasQr = searchParams.has('qr');
  const hasVer = searchParams.has('v');
  if (!hasQr && !hasVer) {
    return null;
  }

  const verValues = searchParams.getAll('v');
  if (verValues.length > 1) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat: 'deep_link',
      message: 'Ambiguous SecurePay scan link: duplicate version parameter.',
    };
  }
  if (verValues.length === 1 && verValues[0] !== SECUREPAY_DEEPLINK_VERSION) {
    return {
      ok: false,
      code: 'UNSUPPORTED_VERSION',
      sourceFormat: 'deep_link',
      message: `Unsupported SecurePay deep-link version '${verValues[0]}'.`,
    };
  }

  const qrValues = searchParams.getAll('qr');
  if (qrValues.length === 0 || !qrValues[0].trim()) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat: 'deep_link',
      message: 'This SecurePay scan link is missing payment QR data.',
    };
  }
  if (qrValues.length > 1) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat: 'deep_link',
      message: 'Ambiguous SecurePay scan link: multiple QR parameters were supplied.',
    };
  }

  return validateExtractedEnvelope(qrValues[0], 'deep_link');
}

/**
 * Single shared parser for camera scans, image uploads, and SecurePay deep links.
 */
export function parseSecurePayQrInput(rawInput, options = {}) {
  if (typeof rawInput !== 'string' || !rawInput.trim()) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      message: 'QR content is empty.',
    };
  }

  const trimmed = rawInput.trim();

  // Path 1: Existing raw JSON signed envelope format
  if (trimmed.startsWith('{')) {
    return validateExtractedEnvelope(trimmed, 'raw_json');
  }

  const looksLikeRelativePath = trimmed.startsWith('/');
  const schemeMatch = trimmed.match(/^([a-zA-Z][a-zA-Z\d+.-]*):/);

  if (!looksLikeRelativePath && !schemeMatch) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      message: 'This QR code is not a valid SecurePay signed QR or scan link.',
    };
  }

  if (utf8ByteLength(trimmed) > MAX_QR_DEEPLINK_BYTES) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat: 'deep_link',
      message: 'QR deep link exceeds the maximum permitted size.',
    };
  }

  if (looksLikeRelativePath && trimmed.startsWith('//')) {
    return {
      ok: false,
      code: 'UNSUPPORTED_DEEP_LINK',
      sourceFormat: 'deep_link',
      message: 'Unsupported protocol-relative SecurePay link format.',
    };
  }

  if (schemeMatch) {
    const scheme = schemeMatch[1].toLowerCase();
    if (scheme !== 'http' && scheme !== 'https') {
      return {
        ok: false,
        code: 'UNSUPPORTED_DEEP_LINK',
        sourceFormat: 'deep_link',
        message: 'Unsupported QR link scheme. Only SecurePay HTTP(S) links or signed JSON payloads are supported.',
      };
    }
  }

  let parsedUrl;
  try {
    parsedUrl = looksLikeRelativePath
      ? new URL(trimmed, 'https://securepay.local')
      : new URL(trimmed);
  } catch {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat: 'deep_link',
      message: 'QR link URL is malformed.',
    };
  }

  if (!looksLikeRelativePath) {
    const allowedOrigins = getAllowedDeepLinkOrigins(options.allowedOrigins);
    if (!allowedOrigins.has(parsedUrl.origin)) {
      return {
        ok: false,
        code: 'UNSUPPORTED_DEEP_LINK',
        sourceFormat: 'deep_link',
        message: 'External or untrusted URLs cannot be processed as SecurePay payment QRs.',
      };
    }
  }

  const normalizedPath = parsedUrl.pathname.replace(/\/+$/, '') || '/';
  if (normalizedPath !== SECUREPAY_SCAN_PATH) {
    return {
      ok: false,
      code: 'UNSUPPORTED_DEEP_LINK',
      sourceFormat: 'deep_link',
      message: 'This SecurePay link does not point to the customer QR verification route.',
    };
  }

  const searchResult = parseSecurePaySearchParams(parsedUrl.searchParams);
  if (!searchResult) {
    return {
      ok: false,
      code: 'MALFORMED_QR',
      sourceFormat: 'deep_link',
      message: 'This SecurePay scan link is missing payment QR data.',
    };
  }

  return searchResult;
}

