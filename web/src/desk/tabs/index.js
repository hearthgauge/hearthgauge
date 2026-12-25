// Every tab of the workbench, one module each. A new tab: its module, and one line here. The page opens on
// Overview; every tab loads when first shown.
import { lazyTab } from '../registry.js';

lazyTab('character', () => import('../character/index.js'));
lazyTab('damage', () => import('./damage.js'));
lazyTab('fight', () => import('./fight.js'));
lazyTab('overview', () => import('./overview.js'));
lazyTab('slot', () => import('./slot.js'));
lazyTab('stats', () => import('./stats.js'));
lazyTab('survival', () => import('./survival.js'));
lazyTab('leveling', () => import('./leveling.js'));
lazyTab('rules', () => import('./rules.js'));
lazyTab('assumptions', () => import('./assumptions.js'));
lazyTab('compare', () => import('../compare/index.js'));
