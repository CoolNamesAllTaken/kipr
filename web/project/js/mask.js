// The 3D view's Soldermask choice: default on, remembered per browser, off is also in the URL (mask=0).
import { createPref } from './pref.js';

const pref = createPref('kipr.3d.mask', 'mask', true);

export const maskShown = pref.get;
export const setMaskShown = (on) => pref.set(on);
export const maskFromParams = (params) => pref.fromParams(params);
export const maskParam = () => pref.param();
export const onMask = (fn) => pref.on(fn);
