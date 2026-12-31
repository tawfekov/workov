// Simple commands the pet understands on its own, in English and Arabic, without asking Claude. Anything else returns null.
'use strict';
(function (root, make) { if (typeof module === 'object' && module.exports) module.exports = make(); else root.PetWords = make(); })(typeof self !== 'undefined' ? self : globalThis, function () {
  const RULES = [
    ['hush', /^(stop( talking)?|be quiet|quiet|hush|shut up|enough|wait|وقف|توقف|اسكت|خلص|يكفي|اصمت|استني|بس خلص)$/],
    ['sleep', /^(go to )?(sleep|bed)$|^good ?night$|^(نم|نام|روح نام|اذهب للنوم|تصبح على خير)$/],
    ['wake', /^wake( up)?$|^(اصحي|اصحي|استيقظ|قوم)$/],
    ['laugh', /^laugh$|^(اضحك|اضحكي)$/], ['cry', /^cry$|^(ابكي|ابك|عيط)$/],
    ['flip', /^(back ?flip|front ?flip|flip( over)?|somersault)$|^(اتشقلب|تشقلب|شقلبه|شقلب|اقلب|انقلب|اقلب حالك|فليب)$/],
    ['spin', /^(spin( around)?|rotate|turn around|twirl)$|^(در|دور|لف|لفي|استدر|دور حول نفسك|لف حول نفسك|برم|ابرم)$/], ['jump', /^(jump( up)?|hop|leap)$|^(اقفز|اقفزي|نط|نطي|نطه|قفز|قفزه)$/],
    ['walk', /^(move( around)?|walk( around)?|run( around)?|go for a walk)$|^(تحرك|تحركي|امشي|امش|اتحرك|اركض|تمشي)$/],
    ['left-bit', /^((go|move|walk|step|come|hop) )?(just )?(a (little )?bit|a little|slightly|little) (to )?(the )?left( side)?$|^((go|move|walk|step|come|hop) )?(to )?(the )?left (just )?(a (little )?bit|a little|slightly|more)$|^step (to )?(the )?left$|^(روح |اذهب |تحرك |امشي |قرب )?((شوي|قليلا|شويه) (ع |علي |الي )?(لل|عال|عل|ال|ل)?(يسار|شمال)|(ع |علي |الي )?(لل|عال|عل|ال|ل)?(يسار|شمال) (شوي|قليلا|شويه))$/],
    ['right-bit', /^((go|move|walk|step|come|hop) )?(just )?(a (little )?bit|a little|slightly|little) (to )?(the )?right( side)?$|^((go|move|walk|step|come|hop) )?(to )?(the )?right (just )?(a (little )?bit|a little|slightly|more)$|^step (to )?(the )?right$|^(روح |اذهب |تحرك |امشي |قرب )?((شوي|قليلا|شويه) (ع |علي |الي )?(لل|عال|عل|ال|ل)?يمين|(ع |علي |الي )?(لل|عال|عل|ال|ل)?يمين (شوي|قليلا|شويه))$/],
    ['left', /^((go|move|walk) )?(to )?(the )?left( side)?( of the screen)?$|^(روح |اذهب |تحرك )?(يسار|شمال|اليسار|لليسار|الي اليسار|عاليسار|عاليسار|عالشمال|ع اليسار|ع الشمال|علي اليسار)$/],
    ['right', /^((go|move|walk) )?(to )?(the )?right( side)?( of the screen)?$|^(روح |اذهب |تحرك )?(يمين|اليمين|لليمين|الي اليمين|عاليمين|ع اليمين|علي اليمين)$/],
    ['center', /^((go|move|walk) )?(to )?(the )?(center|centre|middle)( of the screen)?$|^(روح |اذهب |تحرك )?(الوسط|للوسط|الي الوسط|عالنص)$/],
    ['whip', /^(work|get to work|back to work)$|^(اشتغل|اعمل|ارجع للشغل|يلا شغل)$/],
  ];
  const plain = (s) => String(s || '').toLowerCase().replace(/[\u064b-\u0652\u0640]/g, '').replace(/[أإآ]/g, 'ا').replace(/[.,!?؟،'"]/g, '').replace(/\s+/g, ' ').replace(/^ ?(please|من فضلك|لو سمحت) | (please|من فضلك|لو سمحت) ?$/g, '').trim();
  // words around a command that change nothing: "hey Pico, can you do a flip for me please"
  const EXTRA = /^(hey|hi|ok|okay|now|please|just|and|then|again|can you|could you|will you|would you|i want you to|you|do|make|a|an|the|one|for me|big|يا|هلق|هلا|الان|طيب|ممكن|بدي|بدي ياك|اريدك ان|اريد منك ان|فيك|سوي|اعمل|لي|من فضلك|لو سمحت|كمان|مره|واحده|واحد) | (now|please|again|for me|once|one more time|one time|هلق|هلا|الان|كمان|كمان مره|مره|مره ثانيه|لي|من فضلك|لو سمحت)$/;
  const bare = (t, name) => { t = t.split(' ').filter((w) => w && w !== name).join(' '); for (let i = 0; i < 8; i++) { const u = t.replace(EXTRA, '').trim(); if (u === t || !u) break; t = u; } return t; };
  const YES = /^(yes|yeah|yep|sure|ok|okay|do it|go ahead|confirm|yes please|نعم|اي|ايوه|ايوا|اكيد|تمام|موافق|ماشي|نفذ)$/, NO = /^(no|nope|cancel|stop|dont|do not|never mind|no thanks|لا|لا شكرا|الغي|الغ|الغاء|بلاش|توقف)$/;
  const answer = (s) => { const t = plain(s); return YES.test(t) ? true : NO.test(t) ? false : null; };
  // the pet's own words coming back through the speakers: nearly every word is one it just said
  const echo = (heard, said) => { const h = plain(heard).split(' ').filter(Boolean), s = new Set(plain(said).split(' ')); return h.length > 2 && h.filter((w) => s.has(w)).length / h.length >= 0.8; };
  return { answer, echo, match(s, name) { const t = plain(s).replace(/ة/g, 'ه').replace(/ى/g, 'ي'), u = bare(t, plain(name || 'pico')); if (t.split(' ').length > 9) return null; const r = RULES.find(([, re]) => re.test(t) || re.test(u)); return r ? r[0] : null; }, plain };
});
