"""Fixed wording: flag labels (EN and FR), disclosure flags, limitation labels, role labels and the ``STRINGS`` of the rendered Markdown.
Pure data, no dependency inside the package.
"""
from __future__ import annotations



FLAG_LABELS: dict = {
    "assumes_endgame_tomes": "assumes endgame ability tomes (+8 on every ability), which the player must own",
    "assumes_past_lives": "assumes the past lives listed under requirements; a character without them is weaker",
    "needs_dark_gift_shrine": "needs the Dark Gift shrine (Alter Dark Gift) to take the dark gift feats",
    "review": "flagged for review by the generator (round 4: most proposals carry it); read the other flags to see why",
    "below_seed_at_tier2": "scores below the published build it was derived from at tier 2",
    "below_seed_at_tier1": "scores below the published build it was derived from on the sheet-only estimate",
    "below_anchor_median": "scores below the median of the published anchor builds of its engine",
    "dominated_by_published": "is dominated by a published build (same or better on every axis)",
    "dominated_by_seed_at_tier2": "is dominated by its own seed at tier 2",
    "below_audit_gate": "did not pass the robustness audit gate",
    "d_share_gt_50": "more than half of its gain over the seed rests on level-D (default) assumptions",
    "fragile_to_assumptions": "its ranking is fragile: it changes under other plausible assumptions",
    "engine_unsupported": "its damage engine has no published reference, so the DPS numbers are model units only",
    "engine_dispersion": "the engine's published builds disagree widely, so the DPS estimate is loose",
    "caster_rotation_D": "the caster rotation is a level-D default, not a measured one",
    "focus_off_rotation": "it takes spell-focus feats outside the modelled rotation",
    "feat_half_effect": "it holds a feat whose effect is only half modelled",
    "feat_unused_by_engine": "it holds a feat the damage engine does not use",
    "iconic_class_override": "it overrides the iconic class rules of its race",
    "stat_outside_kb": "its ability scores lie outside the range of the published builds",
    "glass_cannon": "high damage with a low survival margin (glass cannon)",
    "above_kb_envelope": "its DPS is above everything published for this engine; treat it with suspicion",
    "cold_start": "the generator started without a usable published seed",
    "novel": "contains components no published build uses",
    "kit_unavailable": "the reference gear kit is not available for this engine",
    "interval_degenerate": "the uncertainty interval of its estimate collapsed",
    "gear_inadequate": "its gear is inadequate for the engine",
    "engine_mismatch": "the build looks like another engine than the one requested",
}


FLAG_LABELS_FR: dict = {
    "assumes_endgame_tomes": "suppose des tomes de caracteristiques de fin de jeu (+8 partout), que le joueur doit posseder",
    "assumes_past_lives": "suppose les vies passees listees dans les prerequis ; sans elles le personnage est plus faible",
    "needs_dark_gift_shrine": "demande le sanctuaire du Don Sombre (Alter Dark Gift) pour prendre les dons du Don Sombre",
    "review": "marque a relire par le generateur (en tour 4 la plupart des propositions l'ont) ; lire les autres alertes pour la raison",
    "below_seed_at_tier2": "est sous le build publie dont il derive au niveau 2",
    "below_seed_at_tier1": "est sous le build publie dont il derive sur l'estimation de fiche seule",
    "below_anchor_median": "est sous la mediane des builds publies de reference de son moteur",
    "dominated_by_published": "est domine par un build publie (egal ou meilleur sur tous les axes)",
    "dominated_by_seed_at_tier2": "est domine par sa propre graine au niveau 2",
    "below_audit_gate": "n'a pas passe le seuil de l'audit de robustesse",
    "d_share_gt_50": "plus de la moitie de son gain sur la graine repose sur des hypotheses de niveau D (par defaut)",
    "fragile_to_assumptions": "son classement est fragile : il change avec d'autres hypotheses plausibles",
    "engine_unsupported": "son moteur de degats n'a pas de reference publiee : les DPS sont des unites du modele",
    "engine_dispersion": "les builds publies du moteur divergent beaucoup : l'estimation de DPS est large",
    "caster_rotation_D": "la rotation du lanceur de sorts est un defaut de niveau D, pas une mesure",
    "focus_off_rotation": "prend des dons de focalisation hors de la rotation modelisee",
    "feat_half_effect": "tient un don dont l'effet n'est modelise qu'a moitie",
    "feat_unused_by_engine": "tient un don que le moteur de degats n'utilise pas",
    "iconic_class_override": "contourne les regles de classe iconique de sa race",
    "stat_outside_kb": "ses caracteristiques sortent de la plage des builds publies",
    "glass_cannon": "gros degats, faible marge de survie (canon de verre)",
    "above_kb_envelope": "son DPS depasse tout ce qui est publie pour ce moteur ; a prendre avec mefiance",
    "cold_start": "le generateur est parti sans graine publiee utilisable",
    "novel": "contient des composants qu'aucun build publie n'utilise",
    "kit_unavailable": "le kit d'equipement de reference n'existe pas pour ce moteur",
    "interval_degenerate": "l'intervalle d'incertitude de son estimation s'est effondre",
    "gear_inadequate": "son equipement est inadapte au moteur",
    "engine_mismatch": "le build ressemble a un autre moteur que celui demande",
}


# Leveling flags (round 6): printed with the leveling section; the first two are the mandatory disclosures (LQ-15 for the agent).
FLAG_LABELS.update({
    "no_monster_reference": "the leveling comparison has no monster or timing reference: it is relative to other builds, not a statement about any quest or difficulty",
    "trust_rung_T0": "the leveling plan is report-only (trust rung T0): the generator did not search or prune by leveling",
    "ap_order_derived": "the order of enhancement purchases is derived by a rule (nested, no respec), not searched",
    "leveling_gear_D": "the gear assumed while leveling is a default (none or cannith crafting), not a verified loadout",
    "caster_clear_D": "the caster's clearing speed at low levels is a default assumption, not a measurement",
    "difficulty_not_scaled": "the chosen difficulty does not scale the leveling comparison",
    "dimension_dropped_no_signal": "one leveling dimension carried no signal and was dropped",
    "worlds_not_swept": "alternative assumption worlds were not swept",
    "engine_ambiguous": "the build resembles more than one damage engine; the engine numbers rest on the one requested",
})


FLAG_LABELS_FR.update({
    "no_monster_reference": "la comparaison de montee de niveau n'a aucune reference de monstres ni de duree : elle est relative aux autres builds, pas une affirmation sur une quete ou une difficulte",
    "trust_rung_T0": "le plan de montee est un simple rapport (rang de confiance T0) : le generateur n'a ni cherche ni elague selon la montee de niveau",
    "ap_order_derived": "l'ordre d'achat des ameliorations est derive par une regle (imbrique, sans respec), pas cherche",
    "leveling_gear_D": "l'equipement suppose pendant la montee est un defaut (aucun ou craft Cannith), pas un equipement verifie",
    "caster_clear_D": "la vitesse de nettoyage du lanceur de sorts aux bas niveaux est une hypothese par defaut, pas une mesure",
    "difficulty_not_scaled": "la difficulte choisie ne change pas la comparaison de montee",
    "dimension_dropped_no_signal": "une dimension de la montee ne portait aucun signal et a ete ecartee",
    "worlds_not_swept": "les mondes d'hypotheses alternatives n'ont pas ete balayes",
    "engine_ambiguous": "le build ressemble a plusieurs moteurs de degats ; les chiffres reposent sur celui demande",
})


DISCLOSURE_FLAGS = ("no_monster_reference", "trust_rung_T0", "assumes_endgame_tomes", "assumes_past_lives", "needs_dark_gift_shrine", "review", "below_seed_at_tier2", "below_anchor_median",
                    "dominated_by_published", "d_share_gt_50", "fragile_to_assumptions", "engine_unsupported", "engine_dispersion", "caster_rotation_D",
                    "focus_off_rotation", "feat_half_effect", "iconic_class_override", "stat_outside_kb", "glass_cannon", "above_kb_envelope", "cold_start")


LIMITATION_LABELS = {
    "leveling_order_derived": ("The leveling order is derived by a rule (nested purchases, no respec), not searched.", "L'ordre de montee est derive par une regle (achats imbriques, sans respec), pas cherche."),
    "reaper_not_generated": ("Reaper enhancement trees are not generated.", "Les arbres Reaper ne sont pas generes."),
    "leveling_order_not_generated": ("The leveling order (quests, XP route) is not generated.", "L'ordre de montee de niveau (quetes, route d'XP) n'est pas genere."),
    "alter_dark_gift_frozen": ("Dark Gift alterations are frozen as in the seed.", "Les alterations du Don Sombre sont figees comme dans la graine."),
    "duplicate_name_elements_frozen": ("Elements with duplicate names are frozen as in the seed.", "Les elements au nom en double sont figes comme dans la graine."),
    "absolute_dps_not_validated": ("Absolute DPS is not validated against in-game measurements; only ratios to published builds are meaningful.",
                                   "Le DPS absolu n'est pas valide par des mesures en jeu ; seuls les ratios aux builds publies ont un sens."),
    "stances_are_scenario_inputs": ("Stances are scenario inputs, not optimised.", "Les postures sont des entrees du scenario, pas optimisees."),
    "item_access_not_modelled": ("Item obtainability is not modelled.", "L'obtention des objets n'est pas modelisee."),
}


ALWAYS_LIMITS = ("Gear comes from a reference kit or donor builds, not a verified loadout; its obtainability is not verified.",
                 "L'equipement vient d'un kit de reference ou de builds donneurs, pas d'un equipement verifie ; son obtention n'est pas verifiee.")


ROLE_LABELS = {"peak": ("highest damage", "degats maximaux"), "sturdy": ("sturdiest", "le plus solide"), "lowgear": ("least gear-dependent", "le moins dependant de l'equipement"),
               "balanced": ("balanced", "equilibre"), "wildcard": ("wildcard", "joker")}


STRINGS = {
    "en": {"lv_head": "Leveling plan (report only)", "lv_no_monster": "There is no monster or timing reference: the plan compares this build with other builds level by level and says nothing about how any quest or difficulty will feel.",
           "lv_report": "This plan is a report on the finished build (trust rung T0), not a promise of comfort: the generator did not search or prune by leveling, and the purchase order is derived by a rule.",
           "lv_online": "Comes online (reaches the band's target) at level", "lv_never": "The build never reaches the band's target.", "lv_dead": "Dead zones (far below the target)", "lv_none": "none",
           "lv_cols": ["Level", "Class", "State", "New feats", "Enhancement purchases"],
           "best_for": "Best for", "tradeoffs": "Trade-offs", "metric": "Metric", "value": "Value", "verdict": "Engine verdict", "gate": "Gate",
           "gate_ok": "legal strict OK, ddodata {n} errors, re-evaluation identical", "gate_shallow": "legal strict OK as stored by the generator (shallow gate)",
           "derived": "Derived from", "no_origin": "not a published build", "flags": "Assumptions and flags", "requires": "Requires",
           "limits": "Generator limitations", "notes": "Notes: how these numbers were produced",
           "notes_body": ["All numbers come from the engine (`ddoengine`), not from the language model: they were read from the generator's run folder and re-checked by the delivery gate.",
                          "DPS and survival figures are model units relative to the median of published builds of the same engine (1.00 = a typical published build); tier 2 is the detailed evaluation, the lower bound is the cautious figure.",
                          "Evidence levels: E exact rule, M modelled, C calibrated, D default assumption. Level-D assumptions are disclosed above wherever they matter.",
                          "The numbers rank builds against each other; they are not a promise of in-game damage."],
           "tier": {"f2p": "Access assumed: free to play as the engine models it (free races, classes and destinies; item packs gated). Check each build's Requires line for anything that needs buying.",
                    "vip": "Access assumed: the engine's VIP setting, free-to-play content plus what VIP unlocks. Packs and expansions bought separately (Artificer, Favored Soul, iconic races) are not assumed.",
                    "premium": "Access assumed: the engine's widest setting, labelled premium, where every race, class, destiny and pack of its catalog is unlocked. This is NOT a real Premium account, which owns less than VIP: anything a build needs that you do not own must be bought or unlocked, see each build's Requires line."},
           "short_head": "Short answer", "short_why": "Why fewer builds than requested", "refused": "Request not served", "code": "Reason code", "role": "role",
           "verdict_of": "level", "answered_n": "{n} proposals"},
    "fr": {"lv_head": "Plan de montee de niveau (rapport seulement)", "lv_no_monster": "Il n'existe aucune reference de monstres ni de duree : le plan compare ce build aux autres builds niveau par niveau et ne dit rien sur le ressenti d'une quete ou d'une difficulte.",
           "lv_report": "Ce plan est un rapport sur le build termine (rang de confiance T0), pas une promesse de confort : le generateur n'a ni cherche ni elague selon la montee de niveau, et l'ordre d'achat est derive par une regle.",
           "lv_online": "Devient operationnel (atteint la cible de la bande) au niveau", "lv_never": "Le build n'atteint jamais la cible de la bande.", "lv_dead": "Zones mortes (tres sous la cible)", "lv_none": "aucune",
           "lv_cols": ["Niveau", "Classe", "Etat", "Nouveaux dons", "Achats d'ameliorations"],
           "best_for": "Convient a", "tradeoffs": "Compromis", "metric": "Mesure", "value": "Valeur", "verdict": "Verdict du moteur", "gate": "Controle",
           "gate_ok": "legalite stricte OK, ddodata {n} erreur(s), reevaluation identique", "gate_shallow": "legalite stricte OK d'apres le generateur (controle leger)",
           "derived": "Derive de", "no_origin": "pas un build publie", "flags": "Hypotheses et alertes", "requires": "Prerequis",
           "limits": "Limites du generateur", "notes": "Notes : comment ces chiffres ont ete produits",
           "notes_body": ["Tous les chiffres viennent du moteur (`ddoengine`), pas du modele de langage : ils sont lus dans le dossier de run du generateur et reverifies par le controle de livraison.",
                          "Les DPS et la survie sont en unites du modele, relatives a la mediane des builds publies du meme moteur (1,00 = un build publie typique) ; le niveau 2 est l'evaluation detaillee, la borne basse est le chiffre prudent.",
                          "Niveaux de preuve : E regle exacte, M modelise, C calibre, D hypothese par defaut. Les hypotheses de niveau D sont signalees ci-dessus quand elles comptent.",
                          "Les chiffres classent les builds entre eux ; ce n'est pas une promesse de degats en jeu."],
           "tier": {"f2p": "Acces suppose : free to play tel que le moteur le modelise (races, classes et destinees gratuites ; packs d'objets limites). Verifiez la ligne Prerequis de chaque build pour ce qu'il faudrait acheter.",
                    "vip": "Acces suppose : le reglage VIP du moteur, contenu free to play plus ce que VIP debloque. Les packs et extensions achetes a part (Artificer, Favored Soul, races iconiques) ne sont pas supposes.",
                    "premium": "Acces suppose : le reglage le plus large du moteur, nomme premium, ou toutes les races, classes, destinees et packs de son catalogue sont debloques. Ce n'est PAS un vrai compte Premium, qui possede moins que VIP : ce qu'un build exige et que vous n'avez pas doit etre achete ou debloque, voir la ligne Prerequis de chaque build."},
           "short_head": "Reponse courte", "short_why": "Pourquoi moins de builds que demande", "refused": "Demande non servie", "code": "Code", "role": "role",
           "verdict_of": "niveau", "answered_n": "{n} propositions"},
}
