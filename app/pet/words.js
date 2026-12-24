// Simple commands the pet understands on its own, in English and Arabic, without asking Claude. Anything else returns null.
'use strict';
(function (root, make) { if (typeof module === 'object' && module.exports) module.exports = make(); else root.PetWords = make(); })(typeof self !== 'undefined' ? self : globalThis, function () {
  const RULES = [
    ['sleep', /^(go to )?(sleep|bed)$|^good ?night$|^(نم|نام|روح نام|اذهب للنوم|تصبح على خير)$/],
    ['wake', /^wake( up)?$|^(اصحى|اصحي|استيقظ|قوم)$/],
    ['laugh', /^laugh$|^(اضحك|اضحكي)$/], ['cry', /^cry$|^(ابكي|ابك|عيط)$/],
    ['spin', /^(spin|rotate|turn around)$|^(در|دور|لف|استدر)$/], ['jump', /^(jump|hop)$|^(اقفز|نط|قفز)$/],
    ['left', /^((go|move|walk) )?(to )?(the )?left( side)?( of the screen)?$|^(روح |اذهب |تحرك )?(يسار|شمال|لليسار|الى اليسار|عاليسار)$/],
    ['right', /^((go|move|walk) )?(to )?(the )?right( side)?( of the screen)?$|^(روح |اذهب |تحرك )?(يمين|لليمين|الى اليمين|عاليمين)$/],
    ['center', /^((go|move|walk) )?(to )?(the )?(center|centre|middle)( of the screen)?$|^(روح |اذهب |تحرك )?(الوسط|للوسط|الى الوسط|عالنص)$/],
    ['whip', /^(work|get to work|back to work)$|^(اشتغل|اعمل|ارجع للشغل|يلا شغل)$/],
  ];
  const plain = (s) => String(s || '').toLowerCase().replace(/[\u064b-\u0652\u0640]/g, '').replace(/[أإآ]/g, 'ا').replace(/[.,!?؟،'"]/g, '').replace(/\s+/g, ' ').replace(/^ ?(please|من فضلك|لو سمحت) | (please|من فضلك|لو سمحت) ?$/g, '').trim();
  const YES = /^(yes|yeah|yep|sure|ok|okay|do it|go ahead|confirm|yes please|نعم|اي|ايوه|ايوا|اكيد|تمام|موافق|ماشي|نفذ)$/, NO = /^(no|nope|cancel|stop|dont|do not|never mind|no thanks|لا|لا شكرا|الغي|الغ|الغاء|بلاش|توقف)$/;
  const answer = (s) => { const t = plain(s); return YES.test(t) ? true : NO.test(t) ? false : null; };
  return { answer, match(s) { const t = plain(s); const r = RULES.find(([, re]) => re.test(t)); return r ? r[0] : null; }, plain };
});
