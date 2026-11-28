// Wheel and trackpad zoom for our OrbitControls views (the player's map and places, the example dioramas).
//
// Why our own ("zooming is still super hard"): three.js 0.160's OrbitControls scales each wheel event
// by 0.95^(zoomSpeed * |deltaY| / (100 * devicePixelRatio)). A Mac trackpad sends many small events (a few pixels
// each) and a Retina screen halves them again, so one swipe barely moved the camera, whatever zoomSpeed said.
// Here the zoom follows the real scroll distance (lines and pages turned into pixels, no pixel-ratio division), and
// a trackpad pinch (a wheel event with ctrlKey) zooms faster still. Touch-screen pinch stays with OrbitControls.
import * as THREE from 'three';
import type { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

/** Share of the distance per scrolled pixel: a mouse notch (~100 px) zooms ~17%, a trackpad swipe of 300 px ~43%.
 *  (0.0022 felt a little fast: 15% slower.) */
const PER_PX = 0.00187;
/** A pinch on a trackpad sends small deltas; this many times stronger. */
const PINCH = 4;

/** Wheel zoom towards the controls' target, clamped to its min and max distance. `canvas` is the controls' element;
 *  the listener sits on its parent in the capture phase and stops the event, so OrbitControls' own wheel zoom never
 *  runs (its touch pinch keeps working). Returns a function that removes it. */
export function attachWheelZoom(controls: OrbitControls, camera: THREE.Camera, canvas: HTMLElement, strength = 1): () => void {
  const host = canvas.parentElement ?? canvas;
  const offset = new THREE.Vector3();
  const onWheel = (e: WheelEvent) => {
    if (e.target !== canvas) return;
    e.preventDefault();
    e.stopPropagation();
    if (!controls.enabled) return;
    // as OrbitControls does: listeners (e.g. the player pausing its tour) hear the user take the camera
    controls.dispatchEvent({ type: 'start' } as never);
    const px = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? canvas.clientHeight : 1);
    const k = PER_PX * strength * (e.ctrlKey ? PINCH : 1);
    const scale = Math.exp(Math.max(-0.6, Math.min(0.6, px * k)));   // one event never zooms more than ~45%
    offset.copy(camera.position).sub(controls.target);
    offset.setLength(THREE.MathUtils.clamp(offset.length() * scale, controls.minDistance, controls.maxDistance));
    camera.position.copy(controls.target).add(offset);
    controls.update();
    controls.dispatchEvent({ type: 'end' } as never);
  };
  host.addEventListener('wheel', onWheel, { passive: false, capture: true });
  return () => host.removeEventListener('wheel', onWheel, { capture: true });
}
