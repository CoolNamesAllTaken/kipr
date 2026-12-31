// The parts on the board in the layout's Real view: their 3D models seen straight from above or below. Drawn by
// the 3D module (../pcba3d/parts.js; from file:// it is in the module's bundle). One project's models are kept.
import { obj, OFFLINE, loadOfflineBundle } from './util.js';

/** Whether a version of a project comes with a 3D model to take the parts from. */
export function hasParts(project, side) {
  return typeof obj(obj(project?.pcba3d)?.[side])?.glb === 'string';
}

let kept = null; // {slug, picture: Promise}

/** A project's parts picture (pcba3d/parts.js createPartsPicture), its models loaded. */
export function partsPicture(project) {
  if (kept?.slug !== project.slug) {
    kept?.picture.then((p) => p.dispose(), () => {});
    const module = OFFLINE ? loadOfflineBundle() : import('../pcba3d/parts.js');
    const mine = { slug: project.slug };
    mine.picture = module.then((mod) => {
      if (typeof mod?.createPartsPicture !== 'function') throw new Error('the 3D module is not in this build');
      return mod.createPartsPicture(project, new URL('./', document.baseURI).href);
    });
    mine.picture.catch(() => { if (kept === mine) kept = null; }); // try again the next time
    kept = mine;
  }
  return kept.picture;
}
