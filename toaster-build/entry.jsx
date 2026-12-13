// Toast-Insel fürs Dashboard: React + Sonner, gebündelt nach frontend/vendor/sonner.js (npm run build).
// Das Dashboard (Alpine.js) ruft nur window.sonner.toast(...) und window.sonner.render(props) auf.
import { createRoot } from 'react-dom/client';
import { Toaster, toast } from 'sonner';

const icon = name => <svg className="i" aria-hidden="true"><use href={'vendor/icons.svg#' + name} /></svg>;
const ICONS = { success: icon('circle-check'), error: icon('circle-x') };

let root = null;
function render(props = {}) {
  if (!root) {
    let el = document.getElementById('sonner-root');
    if (!el) { el = document.createElement('div'); el.id = 'sonner-root'; document.body.appendChild(el) }
    root = createRoot(el);
  }
  root.render(<Toaster icons={ICONS} {...props} />);
}

window.sonner = { toast, render };
