import React, { useState, useEffect, useRef, useCallback } from 'react';
import * as faceapi from '@vladmandic/face-api';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Badge } from '../components/ui/badge';
import { toast } from 'sonner';
import { Camera, Check, Loader2, RefreshCw, X, ShieldCheck, AlertTriangle, CheckCircle } from 'lucide-react';

const API_URL = process.env.REACT_APP_BACKEND_URL;
const h = () => {
  const t = localStorage.getItem('hrms-token');
  return t ? { 'Authorization': `Bearer ${t}`, 'Content-Type': 'application/json' } : { 'Content-Type': 'application/json' };
};

const MODELS_URL = '/models';

// ============ MODEL LOADER ============
let modelsLoaded = false;

async function loadModels() {
  if (modelsLoaded) return;
  await Promise.all([
    faceapi.nets.tinyFaceDetector.loadFromUri(MODELS_URL),
    faceapi.nets.faceLandmark68Net.loadFromUri(MODELS_URL),
    faceapi.nets.faceRecognitionNet.loadFromUri(MODELS_URL),
  ]);
  modelsLoaded = true;
}

// ============ FACE CAPTURE COMPONENT ============
export function FaceCapture({ onCapture, onCancel, mode = 'register', loading: externalLoading }) {
  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const streamRef = useRef(null);
  const animRef = useRef(null);
  const [modelsReady, setModelsReady] = useState(false);
  const [cameraActive, setCameraActive] = useState(false);
  const [faceDetected, setFaceDetected] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [status, setStatus] = useState('Loading face detection models...');
  const [autoTriggered, setAutoTriggered] = useState(false);
  const faceStableCountRef = useRef(0);

  useEffect(() => {
    loadModels().then(() => {
      setModelsReady(true);
      setStatus('Models loaded. Starting camera...');
      startCamera();
    }).catch(() => setStatus('Failed to load face models. Please refresh the page.'));
    return () => stopCamera();
  }, []);

  const startCamera = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: 480, height: 360, facingMode: 'user' }
      });
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
        setCameraActive(true);
        setStatus('Position your face in the frame');
        detectLoop();
      }
    } catch (err) {
      const denied = err && (err.name === 'NotAllowedError' || err.name === 'PermissionDeniedError');
      setStatus(denied
        ? 'Camera access denied. Please allow camera permission in your browser, then reload the page.'
        : 'Could not start camera. Please ensure no other app is using the camera, then retry.');
    }
  };

  const stopCamera = () => {
    if (animRef.current) cancelAnimationFrame(animRef.current);
    if (streamRef.current) streamRef.current.getTracks().forEach(t => t.stop());
  };

  const detectLoop = useCallback(async () => {
    if (!videoRef.current || videoRef.current.paused) return;
    try {
      // Smaller inputSize (224 vs default 416) + lower scoreThreshold cuts CPU load by ~3-4x
      // making detection much smoother on mid-range Android phones.
      const detection = await faceapi
        .detectSingleFace(videoRef.current, new faceapi.TinyFaceDetectorOptions({ inputSize: 224, scoreThreshold: 0.5 }))
        .withFaceLandmarks();

      if (canvasRef.current && videoRef.current) {
        const ds = { width: videoRef.current.videoWidth, height: videoRef.current.videoHeight };
        faceapi.matchDimensions(canvasRef.current, ds);
        const ctx = canvasRef.current.getContext('2d');
        ctx.clearRect(0, 0, ds.width, ds.height);

        if (detection) {
          setFaceDetected(true);
          const resized = faceapi.resizeResults(detection, ds);
          faceapi.draw.drawDetections(canvasRef.current, resized);
          faceapi.draw.drawFaceLandmarks(canvasRef.current, resized);

          // Auto-trigger: if face stable for ~1.2 seconds in checkin mode (at ~5fps detection rate)
          if (mode === 'checkin' && !autoTriggered) {
            faceStableCountRef.current += 1;
            if (faceStableCountRef.current >= 6) { // ~1.2s at 5fps detection
              setAutoTriggered(true);
              handleCapture();
              return;
            }
          }
        } else {
          setFaceDetected(false);
          faceStableCountRef.current = 0;
        }
      }
    } catch (e) { /* skip frame */ }
    // Throttle to ~5fps instead of 60fps. Detection accuracy is unaffected; CPU usage drops sharply.
    setTimeout(() => {
      animRef.current = requestAnimationFrame(detectLoop);
    }, 200);
  }, [autoTriggered, mode]);

  const handleCapture = async () => {
    if (!videoRef.current || capturing) return;
    setCapturing(true);
    setStatus('Verifying face...');
    try {
      const detection = await faceapi
        .detectSingleFace(videoRef.current, new faceapi.TinyFaceDetectorOptions({ inputSize: 320, scoreThreshold: 0.5 }))
        .withFaceLandmarks()
        .withFaceDescriptor();

      if (!detection) {
        toast.error('No face detected. Please look directly at the camera with good lighting.');
        setCapturing(false);
        setAutoTriggered(false);
        faceStableCountRef.current = 0;
        return;
      }
      const descriptor = Array.from(detection.descriptor);

      // Capture face snapshot as base64 image
      let snapshot = null;
      try {
        const tempCanvas = document.createElement('canvas');
        tempCanvas.width = videoRef.current.videoWidth;
        tempCanvas.height = videoRef.current.videoHeight;
        const ctx = tempCanvas.getContext('2d');
        ctx.drawImage(videoRef.current, 0, 0);
        snapshot = tempCanvas.toDataURL('image/jpeg', 0.5);
      } catch {}

      stopCamera();
      onCapture(descriptor, snapshot);
    } catch (e) {
      toast.error('Face capture failed. Please ensure good lighting and try again.');
      setAutoTriggered(false);
      faceStableCountRef.current = 0;
    }
    setCapturing(false);
  };

  return (
    <div className="space-y-3" data-testid="face-capture">
      {/* Camera View */}
      <div className="relative bg-black rounded-xl overflow-hidden aspect-[4/3] max-w-md mx-auto">
        <video ref={videoRef} className="w-full h-full object-cover" autoPlay muted playsInline />
        <canvas ref={canvasRef} className="absolute inset-0 w-full h-full" />

        {/* Overlay: face guide */}
        <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
          <div className={`w-44 h-56 border-2 rounded-[50%] transition-colors duration-300 ${faceDetected ? 'border-green-400' : 'border-white/40'}`} />
        </div>

        {/* Auto-detect indicator */}
        {mode === 'checkin' && faceDetected && !autoTriggered && (
          <div className="absolute bottom-3 left-1/2 -translate-x-1/2 bg-black/60 text-white text-xs px-3 py-1 rounded-full animate-pulse">
            Hold still... verifying
          </div>
        )}

        {capturing && (
          <div className="absolute inset-0 bg-black/50 flex items-center justify-center">
            <div className="text-center text-white">
              <Loader2 className="w-8 h-8 animate-spin mx-auto mb-2" />
              <p className="text-sm">Verifying face...</p>
            </div>
          </div>
        )}

        {!modelsReady && (
          <div className="absolute inset-0 bg-black/70 flex items-center justify-center">
            <div className="text-center text-white">
              <Loader2 className="w-8 h-8 animate-spin mx-auto mb-2" />
              <p className="text-sm">{status}</p>
            </div>
          </div>
        )}

        {modelsReady && !cameraActive && (
          <div className="absolute inset-0 bg-black/80 flex items-center justify-center px-4">
            <div className="text-center text-white space-y-3 max-w-xs">
              <AlertTriangle className="w-10 h-10 mx-auto text-amber-400" />
              <p className="text-sm">{status}</p>
              <Button size="sm" variant="outline" className="text-slate-900" onClick={() => window.location.reload()} data-testid="camera-reload-btn">
                <RefreshCw className="w-4 h-4 mr-1.5" /> Reload Page
              </Button>
            </div>
          </div>
        )}
      </div>

      {/* Status indicators */}
      <div className="flex items-center justify-center gap-3 flex-wrap">
        <Badge variant={faceDetected ? 'default' : 'secondary'} className={faceDetected ? 'bg-green-100 text-green-800' : ''}>
          {faceDetected ? <Check className="w-3 h-3 mr-1" /> : <X className="w-3 h-3 mr-1" />}
          Face {faceDetected ? 'Detected' : 'Not Found'}
        </Badge>
        {mode === 'checkin' && faceDetected && (
          <Badge className="bg-blue-100 text-blue-700 animate-pulse">
            <Loader2 className="w-3 h-3 mr-1 animate-spin" /> Auto-verifying...
          </Badge>
        )}
      </div>

      {/* Actions — manual capture for register mode */}
      {mode === 'register' && (
        <div className="flex gap-2 justify-center">
          {onCancel && (
            <Button variant="outline" onClick={() => { stopCamera(); onCancel(); }} data-testid="face-cancel-btn">
              Cancel
            </Button>
          )}
          <Button
            onClick={handleCapture}
            disabled={!faceDetected || capturing || externalLoading}
            className="bg-[#DC2626] hover:bg-[#B91C1C] text-white min-w-[150px]"
            data-testid="face-capture-btn"
          >
            {capturing || externalLoading ? (
              <><Loader2 className="w-4 h-4 animate-spin mr-2" /> Processing...</>
            ) : (
              <><Camera className="w-4 h-4 mr-2" /> Capture & Register</>
            )}
          </Button>
        </div>
      )}

      {/* Cancel only for checkin mode */}
      {mode === 'checkin' && onCancel && (
        <div className="flex justify-center">
          <Button variant="outline" size="sm" onClick={() => { stopCamera(); onCancel(); }} data-testid="face-cancel-btn">
            Cancel
          </Button>
        </div>
      )}
    </div>
  );
}

// ============ FACE REGISTRATION PANEL ============
export function FaceRegistrationPanel({ employeeId, isHR = false }) {
  const [faceStatus, setFaceStatus] = useState(null);
  const [showCapture, setShowCapture] = useState(false);
  const [loading, setLoading] = useState(false);
  const submittingRef = useRef(false);

  useEffect(() => {
    if (employeeId) fetchStatus();
  }, [employeeId]);

  const fetchStatus = async () => {
    try {
      const res = await fetch(`${API_URL}/api/face/status/${employeeId}`, { headers: h(), credentials: 'include' });
      if (res.ok) setFaceStatus(await res.json());
    } catch {}
  };

  const handleRegister = async (descriptor, snapshot) => {
    // Hard guard against double-submission from the same client (rapid clicks / multiple captures)
    if (submittingRef.current || loading) return;
    submittingRef.current = true;
    setLoading(true);
    try {
      const res = await fetch(`${API_URL}/api/face/register`, {
        method: 'POST', headers: h(), credentials: 'include',
        body: JSON.stringify({ employee_id: employeeId, descriptor, face_snapshot: snapshot }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Face registration failed. Please try again.');
      toast.success(data.message || 'Face registration submitted. Please wait for HR approval.');
      setShowCapture(false);
      fetchStatus();
    } catch (e) {
      toast.error(e.message);
      // If a duplicate pending request was rejected by backend, refresh status
      // so the UI immediately reflects the pending state.
      if (e.message && e.message.toLowerCase().includes('already submitted')) {
        setShowCapture(false);
        fetchStatus();
      }
    } finally {
      setLoading(false);
      submittingRef.current = false;
    }
  };

  const handleDelete = async () => {
    if (!window.confirm('Remove face registration? Employee will need to re-register.')) return;
    try {
      const res = await fetch(`${API_URL}/api/face/registration/${employeeId}`, {
        method: 'DELETE', headers: h(), credentials: 'include',
      });
      if (!res.ok) throw new Error('Failed');
      toast.success('Face registration removed');
      fetchStatus();
    } catch (e) { toast.error(e.message); }
  };

  if (!employeeId) return null;

  const isPending = !!faceStatus?.pending;
  const isApproved = !!faceStatus?.registered;

  return (
    <Card data-testid="face-registration-panel">
      <CardHeader className="pb-2">
        <CardTitle className="text-sm flex items-center gap-2">
          <Camera className="w-4 h-4 text-[#DC2626]" />
          Face Registration
        </CardTitle>
      </CardHeader>
      <CardContent>
        {showCapture ? (
          <FaceCapture onCapture={handleRegister} onCancel={() => setShowCapture(false)} mode="register" loading={loading} />
        ) : (
          <div className="space-y-3">
            {isApproved ? (
              <div className="flex items-center justify-between p-3 rounded-lg bg-green-50 border border-green-200">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="w-5 h-5 text-green-600" />
                  <div>
                    <p className="text-sm font-medium text-green-800">Face Registered</p>
                    <p className="text-xs text-green-600">
                      Registered on {faceStatus.registration?.created_at ? new Date(faceStatus.registration.created_at).toLocaleDateString('en-IN') : 'N/A'}
                    </p>
                  </div>
                </div>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => setShowCapture(true)} data-testid="face-reregister-btn">
                    <RefreshCw className="w-3 h-3 mr-1" /> Re-register
                  </Button>
                  {isHR && (
                    <Button size="sm" variant="destructive" onClick={handleDelete} data-testid="face-delete-btn">
                      <X className="w-3 h-3 mr-1" /> Remove
                    </Button>
                  )}
                </div>
              </div>
            ) : isPending ? (
              <div className="flex items-center justify-between p-3 rounded-lg bg-blue-50 border border-blue-200" data-testid="face-pending-state">
                <div className="flex items-center gap-2">
                  <Loader2 className="w-5 h-5 text-blue-600 animate-spin" />
                  <div>
                    <p className="text-sm font-medium text-blue-800">Request Submitted</p>
                    <p className="text-xs text-blue-600">
                      Awaiting HR approval{faceStatus.pending_request?.created_at ? ` since ${new Date(faceStatus.pending_request.created_at).toLocaleDateString('en-IN')}` : ''}. You will be notified once approved.
                    </p>
                  </div>
                </div>
                <Button size="sm" variant="outline" disabled data-testid="face-pending-btn">
                  <Loader2 className="w-3 h-3 mr-1 animate-spin" /> Pending
                </Button>
              </div>
            ) : (
              <div className="flex items-center justify-between p-3 rounded-lg bg-amber-50 border border-amber-200">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="w-5 h-5 text-amber-600" />
                  <div>
                    <p className="text-sm font-medium text-amber-800">Face Not Registered</p>
                    <p className="text-xs text-amber-600">Required for face-verified attendance</p>
                  </div>
                </div>
                <Button size="sm" className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" onClick={() => setShowCapture(true)} data-testid="face-register-btn">
                  <Camera className="w-3 h-3 mr-1" /> Register Face
                </Button>
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ============ FACE+GEO CHECK-IN COMPONENT ============
export function FaceGeoCheckIn({ onSuccess, todayRecord }) {
  const [step, setStep] = useState('select'); // select -> geo -> face -> done
  const [action, setAction] = useState(null); // 'check_in' or 'check_out'
  const [location, setLocation] = useState(null);
  const [geoStatus, setGeoStatus] = useState('Getting your location...');
  const [geoError, setGeoError] = useState(null); // { code, message }
  const [loading, setLoading] = useState(false);
  const [doneInfo, setDoneInfo] = useState(null); // {action, time, date, work_hours}
  const [faceMismatchCount, setFaceMismatchCount] = useState(0);
  const submittingRef = useRef(false);

  const alreadyCheckedIn = !!(todayRecord?.check_in);
  const alreadyCheckedOut = !!(todayRecord?.check_out);

  const requestLocation = (selectedAction) => {
    setGeoError(null);
    setGeoStatus('Getting your location...');
    setStep('geo');
    if (!navigator.geolocation) {
      setGeoError({ code: 'unsupported', message: 'Your browser does not support GPS / geolocation.' });
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocation({ lat: pos.coords.latitude, lng: pos.coords.longitude, accuracy: pos.coords.accuracy });
        setGeoStatus('Location acquired');
        setGeoError(null);
        setStep('face');
      },
      (err) => {
        // err.code: 1=PERMISSION_DENIED, 2=POSITION_UNAVAILABLE, 3=TIMEOUT
        let msg = 'Could not get your location. Please try again.';
        if (err.code === 1) msg = 'Location access denied. Please allow location permission for this site and retry.';
        else if (err.code === 2) msg = 'Location is currently unavailable. Make sure GPS / location services are turned ON in your device settings.';
        else if (err.code === 3) msg = 'Location request timed out. Please move to an open area and retry.';
        setGeoError({ code: err.code, message: msg });
        setGeoStatus(msg);
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }
    );
  };

  const startGeo = (selectedAction) => {
    // Guard: do not allow duplicate check-in / check-out for the same day
    if (selectedAction === 'check_in' && alreadyCheckedIn) {
      toast.info('You have already checked in today.');
      return;
    }
    if (selectedAction === 'check_out' && alreadyCheckedOut) {
      toast.info('You have already checked out today.');
      return;
    }
    if (selectedAction === 'check_out' && !alreadyCheckedIn) {
      toast.error('Please check in first before checking out.');
      return;
    }
    setAction(selectedAction);
    requestLocation(selectedAction);
  };

  const retryLocation = () => {
    if (action) requestLocation(action);
  };

  const handleFaceCapture = async (descriptor, _snapshot) => {
    if (!location) return;
    // Hard guard against duplicate API submissions (rapid auto-trigger from face detection loop)
    if (submittingRef.current || loading) return;
    submittingRef.current = true;
    setLoading(true);
    try {
      const res = await fetch(`${API_URL}/api/attendance/face-geo-checkin`, {
        method: 'POST', headers: h(), credentials: 'include',
        body: JSON.stringify({ descriptor, latitude: location.lat, longitude: location.lng, action }),
      });
      const data = await res.json();
      if (!res.ok) {
        // Track face mismatch failures so we can offer a Re-register path after repeated failures
        const detail = data.detail || 'Attendance marking failed. Please try again.';
        if (typeof detail === 'string' && detail.toLowerCase().includes('face does not match')) {
          setFaceMismatchCount((c) => c + 1);
        }
        throw new Error(detail);
      }
      const now = new Date();
      const dateStr = now.toLocaleDateString('en-IN', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' });
      const timeStr = data.action === 'check_in' ? data.record?.check_in : data.record?.check_out;
      const msg = data.action === 'check_in'
        ? `Attendance marked — Checked in on ${dateStr} at ${timeStr}${data.late_mark ? ' (Late)' : ''}`
        : `Attendance marked — Checked out on ${dateStr} at ${timeStr} (${(data.work_hours || 0).toFixed(1)}h worked)`;
      toast.success(msg);
      if (data.requires_approval) {
        toast.info('Note: This attendance requires HR approval as it is outside the allowed time window.');
      }
      setDoneInfo({
        action: data.action,
        time: timeStr,
        date: dateStr,
        work_hours: data.work_hours,
        late_mark: data.late_mark,
        requires_approval: data.requires_approval,
      });
      setFaceMismatchCount(0);
      setStep('done');
      if (onSuccess) onSuccess(data);
    } catch (e) { toast.error(e.message); }
    finally {
      setLoading(false);
      submittingRef.current = false;
    }
  };

  // If both check-in and check-out are already done, hide the whole component (show "day complete" message)
  if (alreadyCheckedIn && alreadyCheckedOut && step === 'select') {
    return (
      <div className="flex flex-col items-center gap-2 py-4 px-3 rounded-lg bg-green-50 border border-green-200" data-testid="face-geo-day-complete">
        <CheckCircle className="w-7 h-7 text-green-600" />
        <p className="text-sm font-semibold text-green-800">Attendance complete for today</p>
        <p className="text-xs text-green-600">In: {todayRecord.check_in} · Out: {todayRecord.check_out}</p>
      </div>
    );
  }

  if (step === 'select') {
    const checkInDisabled = alreadyCheckedIn;
    const checkOutDisabled = !alreadyCheckedIn || alreadyCheckedOut;
    return (
      <div className="space-y-3 py-4" data-testid="face-geo-step-select">
        <p className="text-center text-sm text-slate-600 font-medium mb-3">What would you like to do?</p>
        <div className="grid grid-cols-2 gap-3 max-w-sm mx-auto">
          <button
            type="button"
            onClick={() => startGeo('check_in')}
            disabled={checkInDisabled}
            className={`flex flex-col items-center gap-2 p-4 rounded-xl border-2 transition-all ${
              checkInDisabled
                ? 'border-slate-200 bg-slate-50 opacity-60 cursor-not-allowed'
                : 'border-blue-200 bg-blue-50 hover:bg-blue-100 hover:border-blue-400'
            }`}
            data-testid="face-action-checkin"
          >
            <div className={`w-12 h-12 rounded-full flex items-center justify-center ${checkInDisabled ? 'bg-slate-300' : 'bg-blue-500'}`}>
              <Check className="w-6 h-6 text-white" />
            </div>
            <span className={`text-sm font-semibold ${checkInDisabled ? 'text-slate-500' : 'text-blue-700'}`}>
              {checkInDisabled ? `Checked in at ${todayRecord?.check_in || ''}` : 'Check In'}
            </span>
          </button>
          <button
            type="button"
            onClick={() => startGeo('check_out')}
            disabled={checkOutDisabled}
            className={`flex flex-col items-center gap-2 p-4 rounded-xl border-2 transition-all ${
              checkOutDisabled
                ? 'border-slate-200 bg-slate-50 opacity-60 cursor-not-allowed'
                : 'border-orange-200 bg-orange-50 hover:bg-orange-100 hover:border-orange-400'
            }`}
            data-testid="face-action-checkout"
          >
            <div className={`w-12 h-12 rounded-full flex items-center justify-center ${checkOutDisabled ? 'bg-slate-300' : 'bg-orange-500'}`}>
              <X className="w-6 h-6 text-white" />
            </div>
            <span className={`text-sm font-semibold ${checkOutDisabled ? 'text-slate-500' : 'text-orange-700'}`}>
              {alreadyCheckedOut ? `Checked out at ${todayRecord?.check_out || ''}` : !alreadyCheckedIn ? 'Check In first' : 'Check Out'}
            </span>
          </button>
        </div>
      </div>
    );
  }

  if (step === 'geo') {
    if (geoError) {
      return (
        <div className="flex flex-col items-center gap-3 py-6 px-4" data-testid="face-geo-step-geo-error">
          <div className="w-14 h-14 rounded-full bg-red-100 flex items-center justify-center">
            <AlertTriangle className="w-7 h-7 text-red-600" />
          </div>
          <p className="text-base font-semibold text-red-700 text-center">Location Required</p>
          <p className="text-sm text-slate-600 text-center max-w-xs">{geoError.message}</p>
          {geoError.code === 1 && (
            <div className="bg-amber-50 border border-amber-200 rounded-lg p-3 text-xs text-amber-800 max-w-sm">
              <p className="font-semibold mb-1">How to enable location:</p>
              <ol className="list-decimal pl-4 space-y-0.5">
                <li>Tap the <strong>lock / info icon</strong> next to the URL in your browser</li>
                <li>Set <strong>Location</strong> to <strong>Allow</strong></li>
                <li>Reload the page if needed, then tap <strong>Retry</strong> below</li>
                <li>On phone: also turn on GPS in your device's location settings</li>
              </ol>
            </div>
          )}
          <div className="flex gap-2 mt-2">
            <Button variant="outline" size="sm" onClick={() => { setStep('select'); setGeoError(null); }} data-testid="geo-cancel-btn">
              Cancel
            </Button>
            <Button size="sm" className="bg-[#DC2626] hover:bg-[#B91C1C] text-white" onClick={retryLocation} data-testid="geo-retry-btn">
              <RefreshCw className="w-4 h-4 mr-1.5" /> Retry Location
            </Button>
            <Button size="sm" variant="outline" onClick={() => window.location.reload()} data-testid="geo-reload-btn">
              Reload Page
            </Button>
          </div>
        </div>
      );
    }
    return (
      <div className="flex flex-col items-center gap-3 py-6" data-testid="face-geo-step-geo">
        <Loader2 className="w-8 h-8 animate-spin text-blue-500" />
        <p className="text-sm text-slate-600">{geoStatus}</p>
        <Badge variant="outline" className="text-xs">{action === 'check_in' ? 'Checking In' : 'Checking Out'}</Badge>
      </div>
    );
  }

  if (step === 'done') {
    const isCheckIn = doneInfo?.action === 'check_in';
    return (
      <div className="flex flex-col items-center gap-3 py-6" data-testid="face-geo-step-done">
        <div className="w-16 h-16 rounded-full bg-green-100 flex items-center justify-center">
          <Check className="w-8 h-8 text-green-600" />
        </div>
        <p className="text-lg font-semibold text-green-800">Attendance Marked!</p>
        <div className="text-center space-y-1">
          <p className="text-sm font-medium text-slate-700">
            {isCheckIn ? 'Checked in' : 'Checked out'} on {doneInfo?.date}
          </p>
          <p className="text-sm text-slate-600">at <span className="font-mono font-semibold">{doneInfo?.time}</span></p>
          {!isCheckIn && doneInfo?.work_hours != null && (
            <p className="text-xs text-slate-500">Work hours: {(doneInfo.work_hours || 0).toFixed(1)}h</p>
          )}
          {doneInfo?.late_mark && <Badge className="bg-orange-100 text-orange-700 mt-1">Late Arrival</Badge>}
          {doneInfo?.requires_approval && <Badge className="bg-amber-100 text-amber-700 mt-1">Awaiting HR Approval</Badge>}
        </div>
        <p className="text-xs text-slate-400 mt-2">
          {isCheckIn ? 'Check-in disabled until tomorrow. Use Check Out when leaving.' : 'Day complete. See you tomorrow!'}
        </p>
      </div>
    );
  }

  return (
    <div data-testid="face-geo-step-face">
      <div className="text-center mb-3">
        <Badge className={`${action === 'check_in' ? 'bg-blue-100 text-blue-700' : 'bg-orange-100 text-orange-700'} mb-2`}>
          {action === 'check_in' ? 'Checking In' : 'Checking Out'}
        </Badge>
        <Badge className="bg-green-100 text-green-700 ml-2 mb-2">
          <Check className="w-3 h-3 mr-1" /> GPS OK ({Math.round(location?.accuracy || 0)}m)
        </Badge>
        <p className="text-sm text-slate-600 font-medium mt-1">Look at the camera — face will auto-verify</p>
      </div>

      {faceMismatchCount >= 2 && (
        <div className="bg-amber-50 border border-amber-300 rounded-lg p-3 mb-3 text-xs space-y-2" data-testid="face-mismatch-help">
          <div className="flex items-start gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-600 mt-0.5 flex-shrink-0" />
            <div>
              <p className="font-semibold text-amber-800">Face not matching?</p>
              <p className="text-amber-700">If your appearance has changed (haircut, glasses, beard) or your registered photo is poor quality, please re-register your face from <strong>Settings → Face Registration</strong>. The new photo will need HR approval before you can use it for attendance.</p>
            </div>
          </div>
          <Button size="sm" variant="outline" className="w-full text-amber-700 border-amber-300 hover:bg-amber-100"
            onClick={() => { window.location.href = '/settings'; }}
            data-testid="reregister-from-attendance-btn">
            <RefreshCw className="w-3 h-3 mr-1.5" /> Go to Settings to Re-register
          </Button>
        </div>
      )}

      <FaceCapture onCapture={handleFaceCapture} mode="checkin" loading={loading} />
    </div>
  );
}
