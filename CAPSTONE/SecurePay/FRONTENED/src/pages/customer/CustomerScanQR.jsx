import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import jsQR from 'jsqr';
import {
  AlertCircle,
  AlertTriangle,
  Ban,
  Camera,
  CheckCircle2,
  Clock,
  CreditCard,
  History,
  Link2,
  Loader2,
  RefreshCw,
  ScanLine,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
  Upload,
} from 'lucide-react';
import {
  cancelCustomerPayment,
  confirmCustomerPayment,
  verifyCustomerQr,
} from '../../services/dashboardService';
import {
  parseSecurePayQrInput,
  parseSecurePaySearchParams,
} from '../../utils/qrParser';
import { PageHeader } from '../../components/ui/PageHeader';
import { FeedbackBanner } from '../../components/ui/FeedbackBanner';

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;

const RESULT_STYLES = {
  AWAITING_CONFIRMATION: {
    container: 'border-[#7B3FC6]/35 bg-[#F3EAFE]/55 text-[#172033]',
    icon: ShieldCheck,
    iconColor: 'text-[#5F259F]',
    title: 'QR Verified – Review & Confirm',
  },
  PAYMENT_COMPLETED: {
    container: 'border-emerald-200 bg-emerald-50 text-emerald-950',
    icon: CheckCircle2,
    iconColor: 'text-emerald-600',
    title: 'Payment Successful',
  },
  PAYMENT_CANCELLED: {
    container: 'border-amber-200 bg-amber-50/75 text-slate-900',
    icon: Ban,
    iconColor: 'text-amber-600',
    title: 'Payment Cancelled',
  },
  INVALID_SIGNATURE: {
    container: 'border-rose-200 bg-rose-50 text-rose-950',
    icon: ShieldAlert,
    iconColor: 'text-rose-600',
    title: 'Invalid signature detected',
  },
  EXPIRED_REQUEST: {
    container: 'border-amber-200 bg-amber-50 text-amber-950',
    icon: Clock,
    iconColor: 'text-amber-600',
    title: 'Expired payment request',
  },
  REPLAY_DETECTED: {
    container: 'border-rose-200 bg-rose-50 text-rose-950',
    icon: ShieldOff,
    iconColor: 'text-rose-600',
    title: 'Already used / replay detected',
  },
  REQUEST_CANCELLED: {
    container: 'border-amber-200 bg-amber-50 text-amber-950',
    icon: Ban,
    iconColor: 'text-amber-600',
    title: 'Payment request already cancelled',
  },
  ALREADY_COMPLETED: {
    container: 'border-emerald-200 bg-emerald-50 text-emerald-950',
    icon: CheckCircle2,
    iconColor: 'text-emerald-600',
    title: 'Simulated payment already completed',
  },
  UNTRUSTED_MERCHANT: {
    container: 'border-rose-200 bg-rose-50 text-rose-950',
    icon: AlertTriangle,
    iconColor: 'text-rose-600',
    title: 'Unknown or inactive merchant',
  },
  CHALLENGE_UNAUTHORIZED: {
    container: 'border-rose-200 bg-rose-50 text-rose-950',
    icon: ShieldAlert,
    iconColor: 'text-rose-600',
    title: 'Authorization check failed',
  },
  UNSUPPORTED_VERSION: {
    container: 'border-amber-200 bg-amber-50 text-amber-950',
    icon: AlertCircle,
    iconColor: 'text-amber-600',
    title: 'Unsupported QR format or version',
  },
  UNSUPPORTED_DEEP_LINK: {
    container: 'border-amber-200 bg-amber-50 text-amber-950',
    icon: Link2,
    iconColor: 'text-amber-600',
    title: 'Unsupported or untrusted QR link',
  },
  MALFORMED_QR: {
    container: 'border-amber-200 bg-amber-50 text-amber-950',
    icon: AlertCircle,
    iconColor: 'text-amber-600',
    title: 'Malformed or unsupported QR',
  },
  STAGE4_MIGRATION_REQUIRED: {
    container: 'border-amber-200 bg-amber-50 text-amber-950',
    icon: AlertCircle,
    iconColor: 'text-amber-600',
    title: 'Stage 4 migration required',
  },
  UNAVAILABLE: {
    container: 'border-slate-300 bg-slate-100 text-slate-900',
    icon: AlertCircle,
    iconColor: 'text-slate-600',
    title: 'Verification unavailable',
  },
};

function mapErrorCodeToResultKey(code) {
  switch (code) {
    case 'INVALID_SIGNATURE':
      return 'INVALID_SIGNATURE';
    case 'EXPIRED_REQUEST':
      return 'EXPIRED_REQUEST';
    case 'REPLAY_DETECTED':
      return 'REPLAY_DETECTED';
    case 'REQUEST_CANCELLED':
      return 'REQUEST_CANCELLED';
    case 'ALREADY_COMPLETED':
      return 'ALREADY_COMPLETED';
    case 'CHALLENGE_CUSTOMER_MISMATCH':
    case 'INVALID_CONFIRMATION_TOKEN':
      return 'CHALLENGE_UNAUTHORIZED';
    case 'UNKNOWN_MERCHANT':
    case 'INACTIVE_MERCHANT':
      return 'UNTRUSTED_MERCHANT';
    case 'UNSUPPORTED_VERSION':
      return 'UNSUPPORTED_VERSION';
    case 'UNSUPPORTED_DEEP_LINK':
      return 'UNSUPPORTED_DEEP_LINK';
    case 'MALFORMED_QR':
      return 'MALFORMED_QR';
    case 'STAGE4_MIGRATION_REQUIRED':
      return 'STAGE4_MIGRATION_REQUIRED';
    default:
      return 'UNAVAILABLE';
  }
}

export function CustomerScanQR() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [mode, setMode] = useState('upload');
  const [startingCamera, setStartingCamera] = useState(false);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [decodingImage, setDecodingImage] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [actionPending, setActionPending] = useState(''); // '' | 'paying' | 'cancelling'
  const [scanSource, setScanSource] = useState(null);
  const [result, setResult] = useState(null);

  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const streamRef = useRef(null);
  const rafRef = useRef(null);
  const isMountedRef = useRef(true);
  const verifyingRef = useRef(false);
  const actionSubmittingRef = useRef(false);
  const lastSubmittedRef = useRef('');
  const processedDeepLinkRef = useRef(null);

  const stopCamera = useCallback(() => {
    if (rafRef.current) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        track.stop();
      }
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    if (isMountedRef.current) {
      setStartingCamera(false);
      setCameraActive(false);
    }
  }, []);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      stopCamera();
    };
  }, [stopCamera]);

  const verifyExtractedPayload = useCallback(
    async (rawQrText, sourceKind) => {
      if (!rawQrText || verifyingRef.current) return;
      if (rawQrText === lastSubmittedRef.current) return;

      verifyingRef.current = true;
      lastSubmittedRef.current = rawQrText;
      stopCamera();

      if (isMountedRef.current) {
        setScanSource(sourceKind);
        setActionError('');
        setVerifying(true);
        setResult(null);
      }

      try {
        const data = await verifyCustomerQr(rawQrText);
        if (!isMountedRef.current) return;
        setResult({
          kind: 'AWAITING_CONFIRMATION',
          message:
            data.message ||
            'QR signature verified. Review the details below to complete or cancel your simulated payment.',
          confirmationToken: data.confirmation_token || '',
          challengeExpiresAt: data.challenge_expires_at || null,
          transaction: data.transaction,
          sourceKind,
        });
      } catch (err) {
        if (!isMountedRef.current) return;
        const kind = mapErrorCodeToResultKey(err?.code);
        setResult({
          kind,
          code: err?.code || 'VERIFICATION_FAILED',
          message:
            err?.message ||
            'Unable to verify QR code right now. Please try again.',
          sourceKind,
        });
      } finally {
        verifyingRef.current = false;
        if (isMountedRef.current) {
          setVerifying(false);
        }
      }
    },
    [stopCamera]
  );

  const submitScannedText = useCallback(
    async (rawText, sourceKind) => {
      if (verifyingRef.current || actionSubmittingRef.current) return;
      if (!rawText || rawText === lastSubmittedRef.current) return;

      const parsed = parseSecurePayQrInput(rawText);
      if (!parsed.ok) {
        lastSubmittedRef.current = rawText;
        stopCamera();
        if (isMountedRef.current) {
          setScanSource(sourceKind);
          setActionError('');
          setResult({
            kind: mapErrorCodeToResultKey(parsed.code),
            code: parsed.code,
            message: parsed.message,
            sourceKind,
          });
        }
        return;
      }

      await verifyExtractedPayload(
        parsed.rawQrData,
        parsed.format === 'deep_link' ? 'deep_link' : sourceKind
      );
    },
    [stopCamera, verifyExtractedPayload]
  );

  // Capture /customer/scan?qr=... deep links exactly once without double-decoding.
  useEffect(() => {
    const queryKey = searchParams.toString();
    const parsedRoute = parseSecurePaySearchParams(searchParams);
    if (!parsedRoute) return;
    if (processedDeepLinkRef.current === queryKey) return;

    processedDeepLinkRef.current = queryKey;
    setSearchParams({}, { replace: true });
    setUploadError('');
    setCameraError('');
    setActionError('');
    stopCamera();

    if (!parsedRoute.ok) {
      setScanSource('deep_link');
      setResult({
        kind: mapErrorCodeToResultKey(parsedRoute.code),
        code: parsedRoute.code,
        message: parsedRoute.message,
        sourceKind: 'deep_link',
      });
      return;
    }

    verifyExtractedPayload(parsedRoute.rawQrData, 'deep_link');
  }, [searchParams, setSearchParams, stopCamera, verifyExtractedPayload]);

  const scanFrameLoop = useCallback(() => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || !streamRef.current) return;

    if (video.readyState === video.HAVE_ENOUGH_DATA && video.videoWidth > 0) {
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      if (ctx) {
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        const imageData = ctx.getImageData(0, 0, canvas.width, canvas.height);
        const decoded = jsQR(imageData.data, imageData.width, imageData.height);
        if (decoded?.data) {
          submitScannedText(decoded.data, 'camera');
          return;
        }
      }
    }
    rafRef.current = requestAnimationFrame(scanFrameLoop);
  }, [submitScannedText]);

  async function handleStartCamera() {
    if (
      streamRef.current ||
      cameraActive ||
      startingCamera ||
      verifying ||
      actionSubmittingRef.current
    ) {
      return;
    }
    setCameraError('');
    setUploadError('');
    setActionError('');
    setResult(null);
    lastSubmittedRef.current = '';

    if (
      typeof navigator === 'undefined' ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== 'function'
    ) {
      setCameraError(
        'Camera scanning is not supported in this browser. Please upload a QR image instead.'
      );
      return;
    }

    setStartingCamera(true);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'environment' },
      });
      if (!isMountedRef.current) {
        for (const track of stream.getTracks()) {
          track.stop();
        }
        return;
      }
      streamRef.current = stream;
      setStartingCamera(false);
      setCameraActive(true);
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play().catch(() => {});
      }
      rafRef.current = requestAnimationFrame(scanFrameLoop);
    } catch (err) {
      stopCamera();
      if (!isMountedRef.current) return;
      const name = err?.name || '';
      if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
        setCameraError(
          'Camera permission was denied. Enable camera access in your browser settings or upload a QR image.'
        );
      } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        setCameraError('No camera device was detected. Upload a QR image instead.');
      } else {
        setCameraError('Unable to access camera. You can upload a QR image below.');
      }
    }
  }

  function handleModeChange(nextMode) {
    if (nextMode !== 'camera') {
      stopCamera();
    }
    setMode(nextMode);
    setCameraError('');
    setUploadError('');
  }

  async function handleImageUpload(event) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (verifyingRef.current || actionSubmittingRef.current || decodingImage) return;

    setUploadError('');
    setActionError('');
    setResult(null);
    lastSubmittedRef.current = '';

    if (!file) return;
    if (!file.type.startsWith('image/')) {
      setUploadError('Please select a valid PNG or JPEG image containing a QR code.');
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setUploadError('QR image file exceeds the 5 MB maximum size limit.');
      return;
    }

    setDecodingImage(true);
    try {
      const objectUrl = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        try {
          const canvas = document.createElement('canvas');
          canvas.width = img.width;
          canvas.height = img.height;
          const ctx = canvas.getContext('2d');
          if (!ctx) {
            if (isMountedRef.current) {
              setUploadError('Unable to process image in this browser.');
            }
            return;
          }
          ctx.drawImage(img, 0, 0);
          const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
          const decoded = jsQR(imgData.data, imgData.width, imgData.height);
          if (!decoded?.data) {
            if (isMountedRef.current) {
              setUploadError('No readable QR code was found in the selected image.');
            }
            return;
          }
          submitScannedText(decoded.data, 'upload');
        } finally {
          URL.revokeObjectURL(objectUrl);
          if (isMountedRef.current) {
            setDecodingImage(false);
          }
        }
      };
      img.onerror = () => {
        URL.revokeObjectURL(objectUrl);
        if (isMountedRef.current) {
          setDecodingImage(false);
          setUploadError('The selected image could not be loaded.');
        }
      };
      img.src = objectUrl;
    } catch {
      if (isMountedRef.current) {
        setDecodingImage(false);
        setUploadError('Unable to read the selected QR image.');
      }
    }
  }

  async function handleConfirmPayment() {
    if (
      actionSubmittingRef.current ||
      !result ||
      result.kind !== 'AWAITING_CONFIRMATION' ||
      !result.transaction?.request_id ||
      !result.confirmationToken
    ) {
      return;
    }

    actionSubmittingRef.current = true;
    setActionPending('paying');
    setActionError('');

    try {
      const data = await confirmCustomerPayment({
        request_id: result.transaction.request_id,
        confirmation_token: result.confirmationToken,
      });
      if (!isMountedRef.current) return;
      setResult({
        kind: 'PAYMENT_COMPLETED',
        message: data.message || 'Simulated payment completed successfully.',
        transaction: data.transaction,
        sourceKind: result.sourceKind,
      });
    } catch (err) {
      if (!isMountedRef.current) return;
      if (
        err?.status === 0 ||
        err?.status === 503 ||
        err?.code === 'DATABASE_ERROR' ||
        err?.code === 'NETWORK_ERROR' ||
        err?.code === 'REQUEST_TIMEOUT'
      ) {
        setActionError(
          err?.message ||
            'Connection error while confirming payment. You can retry safely.'
        );
      } else {
        setResult({
          kind: mapErrorCodeToResultKey(err?.code),
          code: err?.code || 'CONFIRMATION_FAILED',
          message:
            err?.message || 'Unable to complete simulated payment for this request.',
          sourceKind: result.sourceKind,
        });
      }
    } finally {
      actionSubmittingRef.current = false;
      if (isMountedRef.current) {
        setActionPending('');
      }
    }
  }

  async function handleCancelPayment() {
    if (
      actionSubmittingRef.current ||
      !result ||
      result.kind !== 'AWAITING_CONFIRMATION' ||
      !result.transaction?.request_id ||
      !result.confirmationToken
    ) {
      return;
    }

    actionSubmittingRef.current = true;
    setActionPending('cancelling');
    setActionError('');

    try {
      const data = await cancelCustomerPayment({
        request_id: result.transaction.request_id,
        confirmation_token: result.confirmationToken,
      });
      if (!isMountedRef.current) return;
      setResult({
        kind: 'PAYMENT_CANCELLED',
        message:
          data.message ||
          'Payment request cancelled. No simulated payment was completed.',
        transaction: data.transaction,
        sourceKind: result.sourceKind,
      });
    } catch (err) {
      if (!isMountedRef.current) return;
      if (
        err?.status === 0 ||
        err?.status === 503 ||
        err?.code === 'DATABASE_ERROR' ||
        err?.code === 'NETWORK_ERROR' ||
        err?.code === 'REQUEST_TIMEOUT'
      ) {
        setActionError(
          err?.message ||
            'Connection error while cancelling request. You can retry safely.'
        );
      } else {
        setResult({
          kind: mapErrorCodeToResultKey(err?.code),
          code: err?.code || 'CANCELLATION_FAILED',
          message: err?.message || 'Unable to cancel this QR payment request.',
          sourceKind: result.sourceKind,
        });
      }
    } finally {
      actionSubmittingRef.current = false;
      if (isMountedRef.current) {
        setActionPending('');
      }
    }
  }

  function handleResetScan() {
    lastSubmittedRef.current = '';
    processedDeepLinkRef.current = null;
    setScanSource(null);
    setActionError('');
    setResult(null);
    setUploadError('');
    setCameraError('');
  }

  const styleCfg = result ? RESULT_STYLES[result.kind] || RESULT_STYLES.UNAVAILABLE : null;
  const ResultIcon = styleCfg?.icon;
  const tx = result?.transaction;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Scan & Verify QR"
        description="Scan a merchant QR code, upload a QR image, or open a SecurePay scan link. Confirm or cancel simulated payments after cryptographic verification."
        badge="M2 & M3 Active"
      />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <section className="bg-white border border-slate-200 rounded-2xl shadow-card p-6 space-y-5">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => handleModeChange('upload')}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium transition-colors ${
                mode === 'upload'
                  ? 'bg-[#5F259F] text-white'
                  : 'bg-[#F7F7FA] text-[#172033] hover:bg-[#F3EAFE]'
              }`}
            >
              <Upload className="w-4 h-4" />
              <span>Upload QR Image</span>
            </button>
            <button
              type="button"
              onClick={() => handleModeChange('camera')}
              className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium transition-colors ${
                mode === 'camera'
                  ? 'bg-[#5F259F] text-white'
                  : 'bg-[#F7F7FA] text-[#172033] hover:bg-[#F3EAFE]'
              }`}
            >
              <Camera className="w-4 h-4" />
              <span>Camera Scanner</span>
            </button>
          </div>

          {mode === 'camera' ? (
            <div className="space-y-4">
              <FeedbackBanner
                type="error"
                message={cameraError}
                onDismiss={() => setCameraError('')}
              />

              <div className="rounded-2xl border border-[#E8E8EF] bg-[#F7F7FA] overflow-hidden min-h-[240px] flex flex-col items-center justify-center p-4 text-center">
                {cameraActive ? (
                  <div className="w-full space-y-3">
                    <div className="inline-flex items-center gap-1.5 text-xs font-medium text-[#5F259F] bg-[#F3EAFE] px-3 py-1 rounded-full">
                      <ScanLine className="w-3.5 h-3.5" />
                      <span>Camera active — scanning for SecurePay QR</span>
                    </div>
                    <video
                      ref={videoRef}
                      playsInline
                      muted
                      className="w-full max-h-64 rounded-xl bg-black object-cover"
                    />
                    <canvas ref={canvasRef} className="hidden" />
                    <button
                      type="button"
                      onClick={stopCamera}
                      className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-[#DC3545] hover:bg-[#B02A37] text-white text-sm font-medium"
                    >
                      Stop Camera
                    </button>
                  </div>
                ) : startingCamera ? (
                  <div className="space-y-3 py-6">
                    <Loader2 className="w-8 h-8 animate-spin text-[#5F259F] mx-auto" />
                    <p className="text-sm font-semibold text-[#172033]">
                      Requesting camera permission...
                    </p>
                    <p className="text-xs text-[#697386] max-w-xs mx-auto">
                      Approve browser camera access to scan a SecurePay QR code.
                    </p>
                  </div>
                ) : (
                  <div className="space-y-3 py-4">
                    <div className="w-12 h-12 rounded-xl bg-white border border-[#E8E8EF] text-[#5F259F] flex items-center justify-center mx-auto">
                      <Camera className="w-6 h-6" />
                    </div>
                    <p className="text-sm font-semibold text-[#172033]">
                      Camera permission is requested only when you start scanning
                    </p>
                    <p className="text-xs text-[#697386] max-w-xs mx-auto">
                      Point your camera at a SecurePay merchant QR code. Camera tracks stop automatically once decoded.
                    </p>
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      <button
                        type="button"
                        onClick={handleStartCamera}
                        disabled={verifying || Boolean(actionPending)}
                        className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-medium shadow-sm disabled:opacity-60"
                      >
                        <ScanLine className="w-4 h-4" />
                        <span>Start Camera Scanner</span>
                      </button>
                      {cameraError && (
                        <button
                          type="button"
                          onClick={() => handleModeChange('upload')}
                          className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg border border-[#E8E8EF] bg-white hover:bg-slate-50 text-[#172033] text-sm font-medium"
                        >
                          <Upload className="w-4 h-4" />
                          <span>Use Image Upload</span>
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <FeedbackBanner
                type="error"
                message={uploadError}
                onDismiss={() => setUploadError('')}
              />

              <label
                htmlFor="qr-image-upload"
                className="border-2 border-dashed border-[#E8E8EF] hover:border-[#5F259F] rounded-2xl bg-[#F7F7FA] p-8 text-center flex flex-col items-center justify-center min-h-[240px] cursor-pointer transition-colors"
              >
                <div className="w-12 h-12 rounded-xl bg-white border border-[#E8E8EF] text-[#5F259F] flex items-center justify-center mb-3 shadow-xs">
                  {decodingImage ? (
                    <Loader2 className="w-6 h-6 animate-spin" />
                  ) : (
                    <Upload className="w-6 h-6" />
                  )}
                </div>
                <span className="text-sm font-semibold text-slate-800">
                  {decodingImage
                    ? 'Decoding selected QR image...'
                    : 'Choose a QR image file (PNG or JPEG)'}
                </span>
                <span className="text-xs text-slate-500 mt-1 max-w-xs">
                  Supports both signed SecurePay deep-link QRs and raw JSON QRs. Decoded locally and verified by the backend.
                </span>
                <input
                  id="qr-image-upload"
                  type="file"
                  accept="image/*"
                  onChange={handleImageUpload}
                  disabled={verifying || decodingImage || Boolean(actionPending)}
                  className="sr-only"
                />
              </label>
            </div>
          )}
        </section>

        <section className="bg-white border border-[#E8E8EF] rounded-2xl shadow-card p-6 flex flex-col justify-center">
          {verifying ? (
            <div className="py-10 text-center flex flex-col items-center gap-3">
              <Loader2 className="w-8 h-8 animate-spin text-[#5F259F]" />
              <p className="text-sm font-semibold text-[#172033]">
                {scanSource === 'deep_link'
                  ? 'Deep-link QR captured — verifying ECDSA signature...'
                  : 'Verifying ECDSA signature & request integrity...'}
              </p>
              <p className="text-xs text-slate-500">
                Checking merchant status, payload integrity, expiry, and replay state in PostgreSQL.
              </p>
            </div>
          ) : result && styleCfg ? (
            <div className={`rounded-2xl border p-5 space-y-4 ${styleCfg.container}`}>
              <div className="flex items-start gap-3">
                <div className="shrink-0 mt-0.5">
                  <ResultIcon className={`w-7 h-7 ${styleCfg.iconColor}`} />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-bold">{styleCfg.title}</h3>
                    {result.kind === 'PAYMENT_COMPLETED' && (
                      <span className="inline-flex items-center rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200 px-2 py-0.5 text-[11px] font-semibold">
                        Completed (Simulated)
                      </span>
                    )}
                    {result.kind === 'PAYMENT_CANCELLED' && (
                      <span className="inline-flex items-center rounded-full bg-amber-100 text-amber-900 border border-amber-300 px-2 py-0.5 text-[11px] font-semibold">
                        Cancelled
                      </span>
                    )}
                    {result.sourceKind === 'deep_link' && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-white/80 px-2 py-0.5 text-[11px] font-medium text-slate-700 border border-black/10">
                        <Link2 className="w-3 h-3" />
                        Deep Link
                      </span>
                    )}
                  </div>
                  <p className="text-sm mt-1 opacity-90">{result.message}</p>
                </div>
              </div>

              {actionError && (
                <FeedbackBanner
                  type="error"
                  message={actionError}
                  onDismiss={() => setActionError('')}
                />
              )}

              {tx && (
                <dl className="bg-white/90 rounded-xl border border-[#E8E8EF] p-4 space-y-2 text-xs text-slate-800">
                  <div className="flex justify-between gap-3">
                    <dt className="text-slate-500">Merchant</dt>
                    <dd className="font-semibold text-right">
                      {tx.merchant_name} ({tx.merchant_code})
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="text-slate-500">Simulated Amount</dt>
                    <dd className="font-bold text-sm text-[#172033]">
                      {tx.currency} {tx.amount}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-3">
                    <dt className="text-slate-500">Request / Tx ID</dt>
                    <dd className="font-mono break-all text-right">{tx.request_id}</dd>
                  </div>
                  {tx.key_id && (
                    <div className="flex justify-between gap-3">
                      <dt className="text-slate-500">Key ID</dt>
                      <dd className="font-mono text-right">{tx.key_id}</dd>
                    </div>
                  )}
                  {result.kind === 'AWAITING_CONFIRMATION' && tx.expires_at && (
                    <div className="flex justify-between gap-3">
                      <dt className="text-slate-500">QR Expires At</dt>
                      <dd className="text-right">
                        {new Date(tx.expires_at).toLocaleString()}
                      </dd>
                    </div>
                  )}
                  {result.kind === 'PAYMENT_COMPLETED' && tx.completed_at && (
                    <div className="flex justify-between gap-3">
                      <dt className="text-slate-500">Completed At</dt>
                      <dd className="text-right">
                        {new Date(tx.completed_at).toLocaleString()}
                      </dd>
                    </div>
                  )}
                  {result.kind === 'PAYMENT_CANCELLED' && tx.cancelled_at && (
                    <div className="flex justify-between gap-3">
                      <dt className="text-slate-500">Cancelled At</dt>
                      <dd className="text-right">
                        {new Date(tx.cancelled_at).toLocaleString()}
                      </dd>
                    </div>
                  )}
                  <p className="pt-2 border-t border-slate-200 text-[11px] text-slate-600">
                    {result.kind === 'PAYMENT_CANCELLED'
                      ? 'No simulated payment was completed and this one-time QR authorization has been invalidated.'
                      : 'Simulation only — no real money, bank, or UPI transfer will occur.'}
                  </p>
                </dl>
              )}

              {result.kind === 'AWAITING_CONFIRMATION' ? (
                <div className="space-y-2.5">
                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      disabled={Boolean(actionPending)}
                      onClick={handleConfirmPayment}
                      className="flex-1 min-w-[140px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] active:bg-[#4B168C] text-white text-sm font-semibold px-4 py-2.5 shadow-sm transition-colors disabled:opacity-60"
                    >
                      {actionPending === 'paying' ? (
                        <Loader2 className="w-4 h-4 animate-spin" />
                      ) : (
                        <CreditCard className="w-4 h-4" />
                      )}
                      <span>{actionPending === 'paying' ? 'Processing...' : 'Pay'}</span>
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(actionPending)}
                      onClick={handleCancelPayment}
                      className="flex-1 min-w-[120px] inline-flex items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white hover:bg-rose-50 hover:text-rose-700 hover:border-rose-300 text-slate-800 text-sm font-semibold px-4 py-2.5 transition-colors disabled:opacity-60"
                    >
                      {actionPending === 'cancelling' ? (
                        <Loader2 className="w-4 h-4 animate-spin" />
                      ) : (
                        <Ban className="w-4 h-4" />
                      )}
                      <span>
                        {actionPending === 'cancelling' ? 'Cancelling...' : 'Cancel'}
                      </span>
                    </button>
                  </div>
                  <button
                    type="button"
                    disabled={Boolean(actionPending)}
                    onClick={handleResetScan}
                    className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-white/80 border border-slate-300 text-slate-700 text-xs font-medium hover:bg-white disabled:opacity-60"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Scan Another QR</span>
                  </button>
                </div>
              ) : result.kind === 'PAYMENT_COMPLETED' ? (
                <div className="flex flex-wrap items-center gap-2.5">
                  <Link
                    to="/customer/history"
                    className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-[#5F259F] hover:bg-[#6D31B5] text-white text-xs font-semibold"
                  >
                    <History className="w-3.5 h-3.5" />
                    <span>View Payment History</span>
                  </Link>
                  <button
                    type="button"
                    onClick={handleResetScan}
                    className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-white border border-slate-300 text-slate-800 text-xs font-medium hover:bg-slate-50"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Scan Another QR</span>
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={handleResetScan}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-white border border-slate-300 text-slate-800 text-xs font-medium hover:bg-slate-50"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  <span>Scan Another QR</span>
                </button>
              )}
            </div>
          ) : (
            <div className="text-center py-8 space-y-2">
              <div className="w-12 h-12 rounded-xl bg-[#F3EAFE] text-[#5F259F] flex items-center justify-center mx-auto mb-3">
                <ScanLine className="w-6 h-6" />
              </div>
              <h3 className="text-base font-semibold text-slate-900">
                Awaiting QR Code
              </h3>
              <p className="text-xs text-slate-500 max-w-xs mx-auto">
                Scan or upload a merchant payment QR code (or open a SecurePay scan link) to verify its ECDSA signature and review before confirming simulated payment.
              </p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
export default CustomerScanQR;
