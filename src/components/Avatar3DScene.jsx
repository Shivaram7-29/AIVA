import React, { Suspense, Component, useEffect, useMemo, useState } from 'react';
import { Canvas } from '@react-three/fiber';
import { ContactShadows } from '@react-three/drei';
import * as THREE from 'three';
import RealisticAvatar from './RealisticAvatar';
import ProceduralAvatar from './ProceduralAvatar';
import InteractiveAvatar from './InteractiveAvatar';

const OFFICE_BACKDROP_URL = '/images/office-skyline.jpg';

const checkWebGLSupport = () => {
  if (typeof document === 'undefined') return false;
  try {
    const canvas = document.createElement('canvas');
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext('webgl2') || canvas.getContext('webgl') || canvas.getContext('experimental-webgl'))
    );
  } catch {
    return false;
  }
};

class AvatarErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error) {
    console.warn('Could not load realistic 3D avatar. Falling back to procedural avatar.', error);
    this.props.avatarProps?.onAvatarReady?.();
  }

  render() {
    if (this.state.hasError) {
      return <ProceduralAvatar {...this.props.avatarProps} />;
    }
    return this.props.children;
  }
}

class SceneErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch() {
    this.props.avatarProps?.onAvatarReady?.();
  }

  render() {
    if (this.state.hasError) {
      return <InteractiveAvatar {...this.props.avatarProps} />;
    }
    return this.props.children;
  }
}

const createWoodTexture = (baseHex = '#5c3822', grainHex = '#422616') => {
  if (typeof document === 'undefined') return null;
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, 256, 256);
  ctx.strokeStyle = grainHex;
  ctx.lineWidth = 2;
  for (let x = 0; x < 256; x += 12) {
    ctx.globalAlpha = 0.22 + ((x % 36) / 100);
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x + 3, 256);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(3, 1);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
};

const useBlurredOfficeTexture = () => {
  const [texture, setTexture] = useState(null);

  useEffect(() => {
    if (typeof document === 'undefined' || typeof Image === 'undefined') return undefined;
    let active = true;
    const img = new Image();
    img.onload = () => {
      if (!active) return;
      const canvas = document.createElement('canvas');
      canvas.width = 1280;
      canvas.height = 720;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      // Preserve natural aspect ratio (cover-fit) with subtle depth-of-field softening
      const cw = canvas.width;
      const ch = canvas.height;
      const iw = img.naturalWidth || img.width || cw;
      const ih = img.naturalHeight || img.height || ch;
      const scale = Math.max(cw / iw, ch / ih);
      const dw = iw * scale;
      const dh = ih * scale;
      const dx = (cw - dw) / 2;
      const dy = (ch - dh) / 2;

      ctx.filter = 'blur(2.2px) brightness(0.96)';
      ctx.drawImage(img, dx, dy, dw, dh);
      ctx.filter = 'none';

      const tex = new THREE.CanvasTexture(canvas);
      tex.colorSpace = THREE.SRGBColorSpace;
      tex.needsUpdate = true;
      setTexture(tex);
    };
    img.src = OFFICE_BACKDROP_URL;

    return () => {
      active = false;
    };
  }, []);

  return texture;
};

function ExecutiveChair() {
  const backGeo = useMemo(() => {
    const s = new THREE.Shape();
    const w = 0.21;
    const h = 0.28;
    const r = 0.05;
    s.moveTo(-w + r, -h);
    s.lineTo(w - r, -h);
    s.quadraticCurveTo(w, -h, w, -h + r);
    s.lineTo(w - 0.02, h - r);
    s.quadraticCurveTo(w - 0.02, h, w - 0.02 - r, h);
    s.lineTo(-w + 0.02 + r, h);
    s.quadraticCurveTo(-w + 0.02, h, -w + 0.02, h - r);
    s.lineTo(-w, -h + r);
    s.quadraticCurveTo(-w, -h, -w + r, -h);
    const geo = new THREE.ExtrudeGeometry(s, {
      depth: 0.05,
      bevelEnabled: true,
      bevelThickness: 0.02,
      bevelSize: 0.015,
      bevelSegments: 3,
    });
    geo.center();
    return geo;
  }, []);

  return (
    <group position={[0, -0.02, -0.22]}>
      {/* Smooth beveled ergonomic leather backrest */}
      <mesh geometry={backGeo} position={[0, 0.05, 0]} castShadow receiveShadow>
        <meshStandardMaterial color="#252932" roughness={0.58} metalness={0.08} />
      </mesh>
      {/* Rounded headrest */}
      <mesh position={[0, 0.37, 0.01]} scale={[1.2, 0.65, 0.45]} castShadow>
        <sphereGeometry args={[0.11, 20, 16]} />
        <meshStandardMaterial color="#1f232c" roughness={0.55} metalness={0.08} />
      </mesh>
    </group>
  );
}

function CorporateInterviewRoom() {
  const officePhotoTex = useBlurredOfficeTexture();
  const deskWood = useMemo(() => createWoodTexture('#5c3822', '#422616'), []);

  return (
    <group>
      {/* Realistic softly-blurred corporate office photograph backdrop */}
      <mesh position={[0, 0.16, -2.15]}>
        <planeGeometry args={[5.45, 3.07]} />
        {officePhotoTex ? (
          <meshBasicMaterial key="photo" map={officePhotoTex} toneMapped={false} />
        ) : (
          <meshBasicMaterial key="fallback" color="#8fb8de" />
        )}
      </mesh>

      {/* Executive office chair behind interviewer */}
      <ExecutiveChair />

      {/* Wooden office desk in lower foreground */}
      <mesh position={[0, -0.3, 0.32]} receiveShadow castShadow>
        <boxGeometry args={[3.1, 0.055, 0.72]} />
        <meshStandardMaterial map={deskWood} color="#6b4228" roughness={0.52} metalness={0.08} />
      </mesh>
      {/* Subtle notepad on desk corner */}
      <mesh position={[-0.48, -0.265, 0.24]} rotation={[0, 0.18, 0]} receiveShadow>
        <boxGeometry args={[0.19, 0.012, 0.25]} />
        <meshStandardMaterial color="#f1f5f9" roughness={0.8} />
      </mesh>
    </group>
  );
}

export default function Avatar3DScene({
  gender = 'male',
  isSpeaking = false,
  isListening = false,
  avatarState = 'idle',
  getAudioVisemes = null,
  onAvatarReady = null,
}) {
  const webglReady = useMemo(() => checkWebGLSupport(), []);
  const avatarProps = { gender, isSpeaking, isListening, avatarState, getAudioVisemes, onAvatarReady };

  useEffect(() => {
    if (!webglReady) {
      onAvatarReady?.();
    }
  }, [webglReady, onAvatarReady]);

  if (!webglReady) {
    return <InteractiveAvatar {...avatarProps} />;
  }

  return (
    <SceneErrorBoundary avatarProps={avatarProps}>
      <Canvas
        camera={{
          position: [0, 0.16, 2.04],
          fov: 35,
          near: 0.1,
          far: 30,
        }}
        shadows
        dpr={[1, 1.5]}
        style={{ width: '100%', height: '100%', background: '#8fb8de' }}
        gl={{
          antialias: true,
          powerPreference: 'high-performance',
          toneMapping: THREE.ACESFilmicToneMapping,
          toneMappingExposure: 1.12,
        }}
      >
        <color attach="background" args={['#8fb8de']} />

        {/* Warm cinematic three-point portrait & office lighting */}
        <hemisphereLight args={['#fff8ee', '#6e4b34', 1.0]} />
        <directionalLight
          position={[-2.2, 2.2, 2.6]}
          intensity={1.5}
          color="#fff4e3"
          castShadow
          shadow-mapSize-width={512}
          shadow-mapSize-height={512}
        />
        <directionalLight position={[2.2, 1.5, 2.3]} intensity={0.85} color="#eef4ff" />
        {/* Warm rim/hair light separating dark brown hair & navy suit from background */}
        <pointLight position={[0.2, 1.05, -0.75]} intensity={1.15} color="#fde68a" />

        <CorporateInterviewRoom />

        <AvatarErrorBoundary avatarProps={avatarProps}>
          <Suspense fallback={null}>
            <RealisticAvatar {...avatarProps} />
          </Suspense>
        </AvatarErrorBoundary>

        <ContactShadows
          position={[0, -0.31, 0.12]}
          opacity={0.35}
          scale={2.8}
          blur={2.0}
          far={1.2}
          color="#1e120a"
        />
      </Canvas>
    </SceneErrorBoundary>
  );
}
