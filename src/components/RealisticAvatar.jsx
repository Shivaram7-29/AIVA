/* Three.js animation requires mutating scene nodes and morph-target arrays in useFrame. */
/* eslint-disable react-hooks/immutability */
import React, { useEffect, useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import { ALL_VISEME_TARGETS } from '../lib/visemeSync';

const MALE_INTERVIEWER_GLB_URL = '/avatars/male-interviewer.glb';
useGLTF.preload(MALE_INTERVIEWER_GLB_URL);

const createFabricTexture = (baseHex, stripeHex, scale = 10) => {
  if (typeof document === 'undefined') return null;
  const canvas = document.createElement('canvas');
  canvas.width = 64;
  canvas.height = 64;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, 64, 64);
  ctx.strokeStyle = stripeHex;
  ctx.lineWidth = 2;
  for (let i = -64; i < 128; i += 6) {
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i + 64, 64);
    ctx.stroke();
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(scale, scale);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
};

const createShirtPlacketGeometry = () => {
  const shape = new THREE.Shape();
  shape.moveTo(-0.068, 0.085);
  shape.lineTo(0.068, 0.085);
  shape.lineTo(0.0, -0.145);
  shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 0.004,
    bevelEnabled: true,
    bevelThickness: 0.002,
    bevelSize: 0.002,
    bevelSegments: 2,
  });
  geo.center();
  return geo;
};

const createLapelGeometry = (side = 1) => {
  const shape = new THREE.Shape();
  shape.moveTo(0, 0.14);
  shape.lineTo(side * 0.052, 0.13);
  shape.lineTo(side * 0.072, 0.045);
  shape.lineTo(side * 0.046, 0.028);
  shape.lineTo(side * 0.064, -0.008);
  shape.lineTo(side * 0.015, -0.145);
  shape.lineTo(0, -0.145);
  shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 0.007,
    bevelEnabled: true,
    bevelThickness: 0.0025,
    bevelSize: 0.002,
    bevelSegments: 2,
  });
  geo.center();
  return geo;
};

const createTieBladeGeometry = () => {
  const shape = new THREE.Shape();
  shape.moveTo(-0.01, 0.085);
  shape.lineTo(0.01, 0.085);
  shape.lineTo(0.02, -0.075);
  shape.lineTo(0, -0.105);
  shape.lineTo(-0.02, -0.075);
  shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 0.004,
    bevelEnabled: true,
    bevelThickness: 0.002,
    bevelSize: 0.0015,
    bevelSegments: 2,
  });
  geo.center();
  return geo;
};

const createCollarWingGeometry = (side = 1) => {
  const shape = new THREE.Shape();
  shape.moveTo(0, 0.028);
  shape.lineTo(side * 0.046, 0.016);
  shape.lineTo(side * 0.038, -0.024);
  shape.lineTo(side * 0.005, -0.008);
  shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: 0.004,
    bevelEnabled: true,
    bevelThickness: 0.002,
    bevelSize: 0.0015,
    bevelSegments: 2,
  });
  geo.center();
  return geo;
};

function TailoredBusinessAttire() {
  const assets = useMemo(() => {
    const suitTex = createFabricTexture('#233c68', '#2d4b80', 10);
    const tieTex = createFabricTexture('#9aa3b2', '#7e8899', 14);
    return {
      suitTex,
      tieTex,
      shirtPlacket: createShirtPlacketGeometry(),
      leftLapel: createLapelGeometry(-1),
      rightLapel: createLapelGeometry(1),
      tieBlade: createTieBladeGeometry(),
      leftCollar: createCollarWingGeometry(-1),
      rightCollar: createCollarWingGeometry(1),
    };
  }, []);

  return (
    <group position={[0, 1.355, 0.112]} rotation={[-0.08, 0, 0]} scale={[1.22, 1.22, 1.1]}>
      {/* Slim form-fitting white dress shirt V-placket */}
      <mesh geometry={assets.shirtPlacket} position={[0, -0.018, 0.006]} castShadow receiveShadow>
        <meshStandardMaterial color="#f8fafc" roughness={0.62} />
      </mesh>

      {/* Crisp white collar band around neck */}
      <mesh position={[0, 0.088, -0.072]} rotation={[0.15, 0, 0]} castShadow>
        <cylinderGeometry args={[0.05, 0.054, 0.032, 24]} />
        <meshStandardMaterial color="#f8fafc" roughness={0.56} />
      </mesh>

      {/* Sculpted left & right collar wings */}
      <mesh
        geometry={assets.leftCollar}
        position={[-0.028, 0.068, -0.012]}
        rotation={[0.18, 0.32, -0.16]}
        castShadow
      >
        <meshStandardMaterial color="#ffffff" roughness={0.52} />
      </mesh>
      <mesh
        geometry={assets.rightCollar}
        position={[0.028, 0.068, -0.012]}
        rotation={[0.18, -0.32, 0.16]}
        castShadow
      >
        <meshStandardMaterial color="#ffffff" roughness={0.52} />
      </mesh>

      {/* Elegant grey woven tie knot + slim blade */}
      <mesh position={[0, 0.056, 0.013]} scale={[1.0, 0.9, 0.65]} castShadow>
        <dodecahedronGeometry args={[0.014, 1]} />
        <meshPhysicalMaterial
          color="#9aa3b2"
          map={assets.tieTex}
          roughness={0.42}
          metalness={0.08}
          sheen={0.3}
          sheenColor="#cbd5e1"
        />
      </mesh>
      <mesh geometry={assets.tieBlade} position={[0, -0.042, 0.013]} castShadow>
        <meshPhysicalMaterial
          color="#9aa3b2"
          map={assets.tieTex}
          roughness={0.42}
          metalness={0.08}
          sheen={0.3}
          sheenColor="#cbd5e1"
        />
      </mesh>

      {/* Tailored navy-blue suit lapels framing the shirt & tie */}
      <mesh
        geometry={assets.leftLapel}
        position={[-0.048, -0.012, 0.01]}
        rotation={[0, 0.14, -0.06]}
        castShadow
        receiveShadow
      >
        <meshPhysicalMaterial
          color="#233c68"
          map={assets.suitTex}
          roughness={0.68}
          metalness={0.04}
          sheen={0.25}
          sheenColor="#4f74b5"
        />
      </mesh>
      <mesh
        geometry={assets.rightLapel}
        position={[0.048, -0.012, 0.01]}
        rotation={[0, -0.14, 0.06]}
        castShadow
        receiveShadow
      >
        <meshPhysicalMaterial
          color="#233c68"
          map={assets.suitTex}
          roughness={0.68}
          metalness={0.04}
          sheen={0.25}
          sheenColor="#4f74b5"
        />
      </mesh>
    </group>
  );
}

const aimBoneWorldDirection = (root, bone, childBone, targetWorldDir) => {
  if (!bone || !childBone || !bone.parent) return;
  root.updateMatrixWorld(true);
  const p0 = new THREE.Vector3();
  const p1 = new THREE.Vector3();
  bone.getWorldPosition(p0);
  childBone.getWorldPosition(p1);
  const curDir = p1.sub(p0).normalize();
  if (curDir.lengthSq() < 1e-6) return;

  const target = targetWorldDir.clone().normalize();
  const worldDelta = new THREE.Quaternion().setFromUnitVectors(curDir, target);
  const parentWorldQuat = new THREE.Quaternion();
  bone.parent.getWorldQuaternion(parentWorldQuat);
  const parentInv = parentWorldQuat.clone().invert();
  const boneWorldQuat = new THREE.Quaternion();
  bone.getWorldQuaternion(boneWorldQuat);

  // newLocal = parentInv * worldDelta * boneWorldQuat
  const nextLocal = parentInv.multiply(worldDelta).multiply(boneWorldQuat);
  bone.quaternion.copy(nextLocal);
  root.updateMatrixWorld(true);
};

const applySeatedPose = (scene, nodes) => {
  // Capture rest quaternions once so React StrictMode re-runs are idempotent
  const resetBone = (bone) => {
    if (!bone) return;
    if (!bone.userData._restQuat) {
      bone.userData._restQuat = bone.quaternion.clone();
    } else {
      bone.quaternion.copy(bone.userData._restQuat);
    }
  };
  [
    nodes.LeftArm,
    nodes.RightArm,
    nodes.LeftForeArm,
    nodes.RightForeArm,
    nodes.LeftHand,
    nodes.RightHand,
    nodes.LeftUpLeg,
    nodes.RightUpLeg,
    nodes.LeftLeg,
    nodes.RightLeg,
  ].forEach(resetBone);

  // 1. Point upper arms naturally downward along sides & slightly forward
  aimBoneWorldDirection(scene, nodes.LeftArm, nodes.LeftForeArm, new THREE.Vector3(0.22, -0.92, 0.32));
  aimBoneWorldDirection(scene, nodes.RightArm, nodes.RightForeArm, new THREE.Vector3(-0.22, -0.92, 0.32));

  // 2. Point forearms forward toward the desk and gently inward
  aimBoneWorldDirection(scene, nodes.LeftForeArm, nodes.LeftHand, new THREE.Vector3(-0.24, -0.25, 0.94));
  aimBoneWorldDirection(scene, nodes.RightForeArm, nodes.RightHand, new THREE.Vector3(0.24, -0.25, 0.94));

  // 3. Seated hip/leg flexion
  const poseBone = (bone, eulerX, eulerY, eulerZ) => {
    if (!bone) return;
    const delta = new THREE.Quaternion().setFromEuler(new THREE.Euler(eulerX, eulerY, eulerZ, 'XYZ'));
    bone.quaternion.multiply(delta);
  };
  poseBone(nodes.LeftUpLeg, -1.48, 0.0, 0.0);
  poseBone(nodes.RightUpLeg, -1.48, 0.0, 0.0);
  poseBone(nodes.LeftLeg, 1.48, 0.0, 0.0);
  poseBone(nodes.RightLeg, 1.48, 0.0, 0.0);
};

export default function RealisticAvatar({
  isSpeaking = false,
  isListening = false,
  avatarState = 'idle',
  getAudioVisemes = null,
  onAvatarReady = null,
}) {
  const { scene, nodes } = useGLTF(MALE_INTERVIEWER_GLB_URL);
  const groupRef = useRef();
  const timeRef = useRef(0);
  const blinkRef = useRef({ value: 0, nextBlinkAt: 2.2 });
  const headPoseRef = useRef({ x: 0, y: 0, z: 0, targetX: 0, targetY: 0 });

  const morphMeshes = useMemo(() => {
    const candidates = [
      nodes.AvatarHead,
      nodes.AvatarEyelashes,
      nodes.AvatarTeethLower,
      nodes.Wolf3D_Head,
      nodes.Wolf3D_Teeth,
    ];
    return candidates.filter((m) => m && m.morphTargetDictionary && m.morphTargetInfluences);
  }, [nodes]);

  const suitFabric = useMemo(() => createFabricTexture('#233c68', '#2d4b80', 12), []);

  useEffect(() => {
    scene.traverse((obj) => {
      if (!obj.isMesh) return;
      obj.castShadow = true;
      obj.receiveShadow = true;

      if ((obj.name === 'AvatarHead' || obj.name === 'AvatarBody') && obj.material) {
        const old = obj.material;
        obj.material = new THREE.MeshPhysicalMaterial({
          map: old.map || null,
          normalMap: old.normalMap || null,
          roughness: 0.56,
          metalness: 0.0,
          sheen: 0.22,
          sheenRoughness: 0.72,
          sheenColor: new THREE.Color('#f3b08e'),
        });
      }

      if ((obj.name === 'AvatarLeftEyeball' || obj.name === 'AvatarRightEyeball') && obj.material) {
        const old = obj.material;
        obj.material = new THREE.MeshPhysicalMaterial({
          map: old.map || null,
          roughness: 0.05,
          metalness: 0.0,
          clearcoat: 1.0,
          clearcoatRoughness: 0.04,
        });
      }

      if (obj.name === 'outfit_top' && obj.material) {
        obj.material = new THREE.MeshPhysicalMaterial({
          map: suitFabric,
          color: new THREE.Color('#233c68'),
          roughness: 0.68,
          metalness: 0.04,
          sheen: 0.25,
          sheenColor: new THREE.Color('#4f74b5'),
        });
      }

      if (obj.name === 'outfit_bottom' && obj.material) {
        obj.material = obj.material.clone();
        obj.material.map = null;
        obj.material.color = new THREE.Color('#192742');
        obj.material.roughness = 0.75;
        obj.material.needsUpdate = true;
      }
    });

    applySeatedPose(scene, nodes);
    onAvatarReady?.();
  }, [scene, nodes, suitFabric, onAvatarReady]);

  useFrame((_, delta) => {
    const dt = Math.min(delta, 0.05);
    timeRef.current += dt;
    const t = timeRef.current;
    const effectiveState = isSpeaking
      ? 'speaking'
      : avatarState === 'thinking'
        ? 'thinking'
        : isListening
          ? 'listening'
          : 'idle';

    // 1. Natural blinking
    const blink = blinkRef.current;
    if (t >= blink.nextBlinkAt) {
      blink.value = THREE.MathUtils.lerp(blink.value, 1, 0.48);
      if (blink.value > 0.92) {
        blink.nextBlinkAt = t + 2.6 + ((Math.sin(t * 13.7) + 1) * 1.6);
      }
    } else {
      blink.value = THREE.MathUtils.lerp(blink.value, 0, 0.38);
    }

    // 2. Natural head movement, posture & eye contact
    const headBone = nodes.Head || nodes.mixamorigHead;
    const neckBone = nodes.Neck || nodes.mixamorigNeck;
    const spineBone = nodes.Spine2 || nodes.mixamorigSpine2;
    const pose = headPoseRef.current;

    if (effectiveState === 'thinking') {
      pose.targetX = 0.04;
      pose.targetY = -0.07;
    } else if (effectiveState === 'listening') {
      pose.targetX = 0.02 + Math.sin(t * 1.4) * 0.016;
      pose.targetY = Math.sin(t * 0.45) * 0.015;
    } else if (effectiveState === 'speaking') {
      pose.targetX = Math.sin(t * 1.1) * 0.016;
      pose.targetY = Math.sin(t * 0.6) * 0.026;
    } else {
      pose.targetX = Math.sin(t * 0.4) * 0.01;
      pose.targetY = Math.sin(t * 0.3) * 0.014;
    }

    pose.x = THREE.MathUtils.lerp(pose.x, pose.targetX, 0.08);
    pose.y = THREE.MathUtils.lerp(pose.y, pose.targetY, 0.08);
    pose.z = Math.sin(t * 0.55) * 0.008;

    if (headBone) {
      headBone.rotation.x = pose.x;
      headBone.rotation.y = pose.y;
      headBone.rotation.z = pose.z;
    }
    if (neckBone) {
      neckBone.rotation.x = pose.x * 0.35;
      neckBone.rotation.y = pose.y * 0.35;
    }
    if (spineBone) {
      spineBone.rotation.x = Math.sin(t * 1.15) * 0.008;
    }

    if (nodes.LeftEye) {
      nodes.LeftEye.rotation.y = -pose.y * 0.48;
      nodes.LeftEye.rotation.x = -pose.x * 0.38;
    }
    if (nodes.RightEye) {
      nodes.RightEye.rotation.y = -pose.y * 0.48;
      nodes.RightEye.rotation.x = -pose.x * 0.38;
    }

    // 3. Facial expressions + phoneme-to-viseme lip synchronization
    const liveVisemes = isSpeaking && typeof getAudioVisemes === 'function' ? getAudioVisemes() : null;
    const hasAudioEnergy = Boolean(liveVisemes && liveVisemes.energy > 0.025);

    const setMorph = (mesh, name, target, speed = 0.36) => {
      const idx = mesh.morphTargetDictionary[name];
      if (idx === undefined) return;
      mesh.morphTargetInfluences[idx] = THREE.MathUtils.lerp(mesh.morphTargetInfluences[idx], target, speed);
    };

    for (const mesh of morphMeshes) {
      setMorph(mesh, 'eyeBlinkLeft', blink.value, 0.52);
      setMorph(mesh, 'eyeBlinkRight', blink.value, 0.52);

      const smileTarget =
        effectiveState === 'listening'
          ? 0.22
          : effectiveState === 'speaking'
            ? 0.12
            : effectiveState === 'thinking'
              ? 0.08
              : 0.16;
      setMorph(mesh, 'mouthSmileLeft', smileTarget, 0.12);
      setMorph(mesh, 'mouthSmileRight', smileTarget, 0.12);
      setMorph(mesh, 'cheekSquintLeft', smileTarget * 0.35, 0.1);
      setMorph(mesh, 'cheekSquintRight', smileTarget * 0.35, 0.1);

      const browInnerTarget =
        effectiveState === 'thinking'
          ? 0.22
          : effectiveState === 'speaking' && hasAudioEnergy
            ? Math.min(0.22, liveVisemes.energy * 0.24)
            : 0.04;
      setMorph(mesh, 'browInnerUp', browInnerTarget, 0.14);
      setMorph(mesh, 'browOuterUpLeft', effectiveState === 'speaking' && hasAudioEnergy ? liveVisemes.energy * 0.12 : 0.02, 0.12);
      setMorph(mesh, 'browOuterUpRight', effectiveState === 'speaking' && hasAudioEnergy ? liveVisemes.energy * 0.12 : 0.02, 0.12);
      setMorph(mesh, 'browDownLeft', effectiveState === 'thinking' ? 0.12 : 0, 0.1);
      setMorph(mesh, 'browDownRight', effectiveState === 'thinking' ? 0.12 : 0, 0.1);

      setMorph(mesh, 'mouthOpen', 0, 0.65);
      for (const targetName of ALL_VISEME_TARGETS) {
        const targetVal = isSpeaking && hasAudioEnergy ? (liveVisemes[targetName] || 0) : 0;
        const speed = targetVal > 0 ? 0.44 : 0.65;
        setMorph(mesh, targetName, targetVal, speed);
      }
    }
  });

  return (
    <group ref={groupRef} position={[0, -1.32, 0]} dispose={null}>
      <primitive object={scene} />
      <TailoredBusinessAttire />
    </group>
  );
}
