import React, { useEffect, useRef, useState } from 'react';
import { Camera, RefreshCw, X, AlertCircle, Check } from 'lucide-react';

interface CameraCaptureModalProps {
  onCapture: (file: File) => void;
  onClose: () => void;
}

export const CameraCaptureModal: React.FC<CameraCaptureModalProps> = ({
  onCapture,
  onClose,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [facingMode, setFacingMode] = useState<'environment' | 'user'>('environment');
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [capturedBlob, setCapturedBlob] = useState<Blob | null>(null);
  const [capturedPreviewUrl, setCapturedPreviewUrl] = useState<string | null>(null);

  const stopStream = () => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
  };

  useEffect(() => {
    let active = true;
    const startCamera = async () => {
      setCameraError(null);
      stopStream();
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        setCameraError(
          'Live camera preview is not supported in this browser. Use the "Take Photo (Phone Camera)" button instead.'
        );
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: {
            facingMode: { ideal: facingMode },
            width: { ideal: 1920 },
            height: { ideal: 1440 },
          },
          audio: false,
        });
        if (!active) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
        }
      } catch (err: any) {
        if (active) {
          setCameraError(
            err?.message ||
              'Unable to access camera. Please grant camera permission or use file/photo upload.'
          );
        }
      }
    };

    if (!capturedPreviewUrl) {
      startCamera();
    }

    return () => {
      active = false;
      stopStream();
    };
  }, [facingMode, capturedPreviewUrl]);

  useEffect(() => {
    return () => {
      if (capturedPreviewUrl && typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(capturedPreviewUrl);
      }
    };
  }, [capturedPreviewUrl]);

  const handleSnap = () => {
    const video = videoRef.current;
    if (!video || video.videoWidth === 0 || video.videoHeight === 0) return;
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(
      (blob) => {
        if (blob) {
          stopStream();
          setCapturedBlob(blob);
          setCapturedPreviewUrl(URL.createObjectURL(blob));
        }
      },
      'image/jpeg',
      0.92
    );
  };

  const handleRetake = () => {
    if (capturedPreviewUrl && typeof URL.revokeObjectURL === 'function') {
      URL.revokeObjectURL(capturedPreviewUrl);
    }
    setCapturedBlob(null);
    setCapturedPreviewUrl(null);
  };

  const handleConfirmPhoto = () => {
    if (!capturedBlob) return;
    const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
    const file = new File([capturedBlob], `scan-${timestamp}.jpg`, {
      type: 'image/jpeg',
    });
    onCapture(file);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-3 sm:p-6">
      <div className="bg-slate-900 text-white rounded-2xl max-w-2xl w-full overflow-hidden shadow-2xl border border-slate-700">
        <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800">
          <div className="flex items-center gap-2 text-sm font-bold">
            <Camera className="w-4 h-4 text-emerald-400" />
            <span>Capture Sales Document</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
            aria-label="Close camera"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-4 space-y-4">
          {cameraError ? (
            <div className="p-4 rounded-xl bg-rose-950/60 border border-rose-700 text-rose-200 text-xs flex items-start gap-2.5">
              <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
              <div>
                <p className="font-semibold">Camera Unavailable</p>
                <p className="mt-1">{cameraError}</p>
              </div>
            </div>
          ) : capturedPreviewUrl ? (
            <div className="rounded-xl overflow-hidden bg-black flex items-center justify-center max-h-[65vh]">
              <img
                src={capturedPreviewUrl}
                alt="Captured document preview"
                className="max-h-[65vh] w-auto object-contain"
              />
            </div>
          ) : (
            <div className="relative rounded-xl overflow-hidden bg-black flex items-center justify-center min-h-[280px] max-h-[65vh]">
              <video
                ref={videoRef}
                autoPlay
                playsInline
                muted
                className="max-h-[65vh] w-full object-contain"
              />
              <div className="pointer-events-none absolute inset-4 border-2 border-dashed border-emerald-400/50 rounded-lg" />
            </div>
          )}

          <p className="text-[11px] text-slate-400 text-center">
            Place the printed receipt or attachment flat under good lighting so all numbers and FS No. are sharp.
          </p>

          <div className="flex flex-wrap items-center justify-center gap-3 pt-1">
            {capturedPreviewUrl ? (
              <>
                <button
                  type="button"
                  onClick={handleRetake}
                  className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl border border-slate-600 bg-slate-800 hover:bg-slate-700 text-xs font-semibold"
                >
                  <RefreshCw className="w-4 h-4" />
                  Retake Photo
                </button>
                <button
                  type="button"
                  onClick={handleConfirmPhoto}
                  className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold shadow-md"
                >
                  <Check className="w-4 h-4" />
                  Use This Scan
                </button>
              </>
            ) : (
              !cameraError && (
                <>
                  <button
                    type="button"
                    onClick={() =>
                      setFacingMode((prev) => (prev === 'environment' ? 'user' : 'environment'))
                    }
                    className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-xl border border-slate-700 bg-slate-800 hover:bg-slate-700 text-xs font-semibold"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    Switch Camera
                  </button>
                  <button
                    type="button"
                    onClick={handleSnap}
                    className="inline-flex items-center gap-2 px-6 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-bold shadow-lg"
                  >
                    <Camera className="w-4 h-4" />
                    Capture Page
                  </button>
                </>
              )
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
