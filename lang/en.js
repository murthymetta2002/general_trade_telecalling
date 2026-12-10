/* ------------------------------------------------------------------------------------------
 * lang/en.js — English: the agent's lines + English words
 *
 * Every language file has the same shape:
 *   code / name / locale   language code, display name, speech locale for the browser voice
 *   words                  extra words this language adds to lang/common.js (yes, no, numbers...)
 *   say                    every sentence the agent can speak, as small functions that fill in
 *                          names and numbers. The dialogue picks WHICH line; numbers always come
 *                          from the tools, so a line can never contain an invented price.
 * The English lines are also shown on screen under every other language as the "English meaning".
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.lang = root.GT.lang || {}; root.GT.lang.en = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // "10 Parachute Coconut Oil 500 ml" and "A, B and C"
  const item = (l) => `${l.qty} ${l.name}`;
  const join = (a) => (a.length <= 1 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]);
  const rs = (n) => `${n} rupees`;
  // Callback time: "today 17:00" -> "today after 17:00"; "15:00-17:00" (shop's preferred window) -> "between 15:00 and 17:00"
  const when = (w) => {
    let m = w.match(/^(\d\d:\d\d)-(\d\d:\d\d)$/);
    if (m) return `between ${m[1]} and ${m[2]}`;
    m = w.match(/^(today|tomorrow)(?: (.+))?$/);
    if (!m) return w;
    const part = { morning: 'morning', afternoon: 'afternoon', evening: 'evening' }[m[2]];
    const day = m[1] === 'today' ? (part ? 'this' : 'today') : 'tomorrow';
    if (!m[2]) return day;
    return part ? `${day} ${part}` : `${day} after ${m[2]}`;
  };

  return {
    code: 'en', name: 'English', native: 'English', locale: 'en-IN',
    words: {
      intents: {
        howAreYou: ['how are you', 'how r u', 'how is it going'],
        thanks: ['thank you', 'thanks', 'thank u'],
      },
    },
    item, join, rs, when,
    say: {
      // --- opening and identity (no shop data is shared until the person confirms) ---
      greet: (p) => `Hello! This is Marico Mitra, the AI ordering assistant from Marico. Am I speaking with ${p.shop}?`,
      greetAsk: (p) => `Just to check, am I speaking with ${p.shop}?`,
      wrongPerson: () => `Sorry for the trouble, I must have the wrong number. Have a good day.`,
      ownerAway: (p) => `No problem. I will call back ${p.when} to speak with the owner. Thank you.`,

      // --- the pitch, built from the pre-call plan ---
      // "Last time" = the shop's own last order from the purchase history; days = how long ago.
      pitch: (p) => `Thank you! You last took ${join(p.items.map(item))} about ${p.days} days ago, so it should be running low by now. Shall I send the same again?`,
      pitchAgain: (p) => `Shall I send ${join(p.items.map(item))} again?`,
      nothingDue: () => `Thank you! What would you like to order today?`,
      askOrder: () => `Which products and how many pieces would you like?`,

      // --- building the order ---
      // Several ways to say the common lines, so the agent does not sound like a recording.
      added: (p) => [`Noted, ${join(p.items.map(item))}.`, `Done, ${join(p.items.map(item))} added.`, `Okay, ${join(p.items.map(item))}.`],
      addedMany: (p) => `Done, all ${p.count} products are added. Your order so far comes to ${rs(p.total)}.`,
      updated: (p) => `Changed ${p.name} to ${p.qty} pieces.`,
      removed: (p) => `Removed ${p.name}.`,
      cancelled: () => `Okay, I have cleared the order.`,
      askQty: (p) => `How many pieces of ${p.name}?` + (p.usual ? ` You usually take ${p.usual}.` : ''),
      whichPack: (p) => (p.qty ? `Sure, ${p.qty} pieces. ` : '') + `${p.family} comes in ${join(p.sizes)}. Which one?`,
      whichProduct: (p) => `Which one do you mean: ${join(p.names)}?`,
      confirmPick: (p) => `By the small one, do you mean ${p.name}?`,
      confirmPickLarge: (p) => `By the big one, do you mean ${p.name}?`,
      noSuchSize: (p) => `${p.family} does not come in that size. It comes in ${join(p.sizes)}. Which one?`,
      unknownProduct: () => `Sorry, which product was that? We have Parachute, Saffola, Livon, Set Wet and Nihar.`,
      whichForQty: (p) => `${p.qty} pieces of which product?`,
      boxUnits: (p) => `I can only take the order in pieces, as I don't have the box size${p.name ? ' for ' + p.name : ''}. How many pieces should I put?`,
      fraction: () => `I can only take whole pieces. How many pieces?`,
      vague: (p) => `How many pieces exactly${p.name ? ' of ' + p.name : ''}?` + (p.last ? ` Last time it was ${p.last}.` : ''),
      overStock: (p) => `Your distributor has only ${p.available} pieces of ${p.name} right now. Shall I put ${p.available}, and note the remaining ${p.short} to follow up later?`,
      outOfStock: (p) => `${p.name} is out of stock at your distributor right now.` + (p.alts && p.alts.length ? ` I can offer ${join(p.alts)} instead, if that helps.` : ''),
      altAskQty: (p) => `How many pieces of ${p.name}?`,
      backorder: (p) => `I have noted ${p.short} more of ${p.name} to follow up when stock arrives.`,
      anythingElse: () => [`Anything else?`, `What else would you like?`, `Anything more for today?`],
      checkHeard: (p) => `Sorry, the line was not clear. Did you say ${join(p.items.map(item))}?`,

      // --- one cross-sell, once, easy to refuse ---
      // Proof from the data (share of similar shops that stock it) + the shop's margin + an easy way out.
      crossSell: (p) => `One suggestion: ${p.peerShare ? `${p.peerShare}% of shops like yours already stock ${p.name}` : `${p.name} is doing well in shops like yours`}. It costs you ${rs(p.price)} and you earn ${rs(p.margin)} on each piece. Shall I add ${p.qty} to try? No problem if not.`,
      forYou: (p) => `For your shop I would suggest ${p.name}. ${p.peerShare ? `${p.peerShare}% of shops like yours stock it, and ` : ''}you earn ${rs(p.margin)} on each piece. Shall I add ${p.qty} to try?`,
      adviceNew: (p) => `Your regular items look fine for now. One thing worth trying is ${p.name}${p.peerShare ? `, ${p.peerShare}% of shops like yours already stock it` : ''}, with ${rs(p.margin)} margin per piece. Shall I add ${p.qty}?`,
      // --- sales help from the shop's own history ---
      advice: (p) => `Going by your past orders, these are due now: ${join(p.items.map(item))}. Shall I send these?`,
      nothingDueNow: () => `Going by your past orders, nothing is due just yet.`,
      lastOrder: (p) => `Your last order, about ${p.days} days ago, had ${join(p.items.map(item))}.`,
      sameAgain: () => `Shall I send the same again?`,
      noHistory: () => `I don't see any past orders for your shop yet.`,
      catalog: () => `We have Parachute coconut oil and hair care, Saffola cooking oils, oats and honey, Livon serum, Set Wet gel and deo, and Nihar hair oil.`,
      remind: (p) => `Last time you also took ${p.qty} ${p.name}. Shall I add that too?`,
      familyLast: (p) => `Last time you took ${join(p.items.map(item))}. How many this time?`,
      areaBest: (p) => `Of the ${p.peers} other shops we supply in ${p.place}, the most bought are ${join(p.items.map((i) => i.name))}.`,
      whatsNew: (p) => `Something new for your shop: ${p.name}. ${p.share}% of ${p.outletType} shops like yours keep it, and you don't have it yet. Shall I add ${p.qty} pieces to try?`,
      suggestAdd: (p) => `You don't keep ${p.name} yet. Shall I add ${p.qty} pieces to try?`,
      areaGap: (p) => `${p.shops} of those shops also take ${p.name}, and you don't keep it yet. Shall I add ${p.qty} pieces to try?`,
      takeUsual: (p) => `Then shall I put the usual ${p.qty} ${p.name}?`,
      callingBack: () => `As you asked, I am calling back.`,
      lastComplaint: () => `About the problem you told us last time: it is with our sales officer.`,
      smallerOrder: (p) => `I understand. Then shall I send a small lot, just ${p.qty} ${p.name}, about ${rs(p.value)}? It is the item that runs out first at your shop.`,
      beforeClose: () => `Just one thing before I read back.`,
      bigQty: (p) => `${p.qty} pieces of ${p.name}? That is much more than your usual ${p.usual}, so I want to be sure. Shall I put ${p.qty}?`,
      priceList: (p) => `For you: ${join(p.items.map((i) => `${i.name} is ${rs(i.price)}`))}.`,
      crossSellNo: () => [`No problem.`, `Okay, no problem.`, `Sure, no worries.`],

      // --- read-back and confirmation ---
      readBack: (p) => `Let me repeat your order: ${join(p.lines.map(item))}. Total ${rs(p.total)} at billing price. Shall I place the order?`,
      confirmAsk: () => `Shall I place the order?`,
      confirmed: (p) => `Your order is placed. Your distributor will deliver it as usual. Thank you, have a good day!`,
      changeWhat: () => `Sure, what should I change?`,
      emptyOrder: () => `There is nothing in the order yet. What would you like?`,

      // --- the retailer's other needs ---
      busy: (p) => `No problem, I will call you back ${p.when}. Thank you!`,
      greetAskYesNo: (p) => `Sorry, I could not hear you clearly. Is this ${p.shop}? Please just say yes or no.`,
      lineUnclear: (p) => `Sorry, the line is not clear. I will call you back ${p.when}. Thank you!`,
      notInterested: () => `Okay, no problem. Thank you for your time, have a good day!`,
      stockedUp: () => `Understood, you have enough stock. I will check with you next time. Thank you!`,
      insight: () => `Thanks for telling me, I will pass that to our sales team.`,
      complaint: () => `Sorry about that. I have recorded your complaint and our sales officer will call you to sort it out.`,
      human: (p) => `Sure. I have asked our sales officer to call you back ${p.when}.`,
      dnc: () => `Understood. We will not call this number again. Sorry for the trouble.`,
      discount: () => `I can't offer any extra discount on this call, but I have noted your request for the sales officer.`,
      discountCond: (p) => `I can't offer a discount, so I will go with ${p.qty} pieces as you said.`,

      // --- questions ---
      price: (p) => `${p.name} is ${rs(p.price)} per piece for you` + (p.mrp ? `, MRP ${rs(p.mrp)}, so you earn ${rs(p.margin)} on each piece.` : '.'),
      inStock: (p) => `Yes, ${p.name} is available.`,
      lowStock: (p) => `${p.name} is available, but only ${p.units} pieces are left with your distributor.`,
      sizes: (p) => `${p.family} comes in ${join(p.sizes)}.`,
      total: (p) => (p.count ? `So far ${p.count} ${p.count === 1 ? 'item' : 'items'}, total ${rs(p.total)}.` : `Nothing is in the order yet.`),
      delivery: () => `The order goes to your distributor right after this call, and they deliver on their usual schedule.`,
      credit: () => `Payment terms stay the same as with your distributor. I can't change them on this call.`,
      whoAmI: () => `I am Marico Mitra, Marico's AI ordering assistant, calling to take your order. If you prefer, I can ask a sales officer to call you.`,
      howAreYou: () => `I am fine, thank you!`,
      thanks: () => `You are welcome!`,
      offTopic: () => `Sorry, I can only help with your Marico order on this call.`,
      notUnderstood: () => `Sorry, I didn't catch that. Could you say it again?`,
      switched: (p) => `Sure, I will speak in ${(p && p.langName) || 'English'}.`,
      goodbye: () => `Thank you, have a good day!`,
      crossSellAgain: (p) => `Shall I add ${p.qty} ${p.name} to try?`,
      filler: () => `One moment please.`,
    },
  };
});
