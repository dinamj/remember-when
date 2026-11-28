// Entry of render.html (see renderScene.ts): exposes window.renderScene for headless Chromium (backend/services/render.py).
import { renderScene } from './renderScene.ts';

window.renderScene = renderScene;
window.renderReady = true;
