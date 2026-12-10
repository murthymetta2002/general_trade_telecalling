/* ------------------------------------------------------------------------------------------
 * lang/common.js — words the agent understands in EVERY call
 *
 * Retailers mix languages ("Parachute ka 10 piece bhej do"), so English, Hinglish (Hindi typed
 * in English letters) and product names are understood whatever the call's language is.
 * Each language file (lang/hi.js, lang/ta.js, ...) adds its own words on top of these.
 *
 * How the lists are used (engine/understand.js): the sentence is lower-cased and split into words;
 * a one-word entry must match a whole word, an entry with spaces must match that exact phrase.
 * To teach the agent a new phrase, add it to the right list here — no other code changes needed.
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.common = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // What the retailer MEANS (intent) -> phrases that signal it. E.g. 'busy' -> call back later.
  const WORDS = {
    yes: ['yes', 'yeah', 'yep', 'yup', 'ok', 'okay', 'okk', 'sure', 'correct', 'right', 'confirm', 'confirmed', 'go ahead',
      'place it', 'place the order', 'book it', 'done', 'fine', 'haan', 'haa', 'han', 'ha', 'haanji', 'hanji', 'ji haan', 'jee haan',
      'theek hai', 'thik hai', 'theek', 'thik', 'sahi hai', 'bilkul', 'chalega', 'kar do', 'kar dijiye', 'bhej do', 'bhej dijiye',
      'pakka', 'speaking', 'bol raha hoon', 'bol rahi hoon', 'bol raha hu', 'bolta hoon', 'bolta hai', 'main hi hoon', 'main hi hu', 'ji bolo', 'ji boliye', 'boliye', 'bataiye', 'haan bolo'],
    no: ['no', 'nope', 'nahi', 'nahin', 'nai', 'mat', 'not now', 'dont', "don't", 'rehne do', 'rahne do', 'rehne dijiye', 'jane do',
      'chhodo', 'chhod do', 'leave it', 'skip', 'skip it', 'abhi nahi', 'nako'],
    done: ["that's all", 'thats all', 'that is all', 'nothing else', 'no more', 'enough', 'bas', 'bas itna', 'bas itna hi', 'itna hi',
      'aur kuch nahi', 'kuch aur nahi', 'bas yahi', 'itna kaafi', 'itna kafi', 'only this', 'just this'],
    busy: ['busy', 'vyast', 'baad mein', 'baad me', 'later', 'call back', 'callback', 'call later', 'phir se call', 'phir call',
      'abhi time nahi', 'time nahi hai', 'customer hai', 'grahak hai', 'call me after', 'call after', 'call me at', 'call me tomorrow',
      'kal call', 'shaam ko call', 'subah call', 'dobara phone karna', 'baad mein phone',
      // "I'll think and tell you" = call back later, never pushed
      'sochke', 'soch ke', 'sochkar', 'soch kar', 'sochta hoon', 'sochti hoon', 'bata dunga', 'bata dungi', 'batata hoon', 'batati hoon',
      'let me think', 'will think', 'think about it', 'let you know'],
    notInterested: ['not interested', 'nahi chahiye', 'kuch nahi chahiye', 'koi order nahi', 'order nahi', 'no order', "don't want",
      'dont want', 'no need', 'zarurat nahi', 'jarurat nahi', 'interest nahi', 'nothing today', 'aaj kuch nahi'],
    stockedUp: ['stock full', 'stock hai abhi', 'maal pada hai', 'maal bhara hai', 'stocked up', 'enough stock', 'already have stock',
      'stock bahut hai', 'stock bhara', 'stock bhara hai', 'pura stock', 'full stock', 'abhi maal hai', 'have stock', 'maal hai abhi'],
    human: ['human', 'real person', 'salesman', 'sales man', 'sales representative', 'sales rep', 'representative', 'manager', 'executive',
      'sales officer', 'person se baat', 'aadmi se baat', 'insaan se baat', 'kisi se baat', 'agent se baat', 'someone from marico',
      'talk to a person', 'speak to a person', 'speak to someone', 'talk to someone', 'asm', 'tso'],
    dnc: ['do not call', "don't call", 'dont call', 'never call', 'stop calling', 'call mat karna', 'call mat karo', 'phone mat karna',
      'phone mat karo', 'dobara call mat', 'dobara phone mat', 'call band karo', 'remove my number', 'number hata do'],
    complaint: ['complaint', 'complain', 'shikayat', 'galat', 'wrong quantity', 'wrong item', 'wrong product', 'wrong order', 'damaged',
      'broken', 'broke', 'toota', 'tooti', 'tuta', 'tuti', 'toot', 'toote', 'tut gaye', 'toot gaye', 'phata', 'phoota', 'phooti', 'leak', 'leaking', 'expired', 'missing', 'kam aaya', 'kam aayi', 'kam aaye',
      'short aaya', 'short supply', 'less quantity', 'came short', 'was short', 'pieces short', 'problem', 'issue', 'galti',
      'expire', 'kharab', 'late aaya', 'late aayi', 'late aaye', 'late aata', 'der se aaya', 'der se aayi', 'der se aaye', 'delivery late', 'late delivery', 'came late', 'arrived late',
      'kharab', 'late delivery', 'delivery nahi aayi', 'nahi pahuncha'],
    discount: ['discount', 'chhoot', 'chhut', 'scheme', 'offer do', 'extra margin', 'margin badhao', 'rate kam', 'kam karo', 'sasta',
      'extra off', 'better rate', 'free do', 'kuch kam', 'rate kam karoge', 'price kam'],
    wrongPerson: ['wrong number', 'galat number', 'main nahi hoon', 'main woh nahi', 'unka number nahi', 'yeh unka number nahi',
      'is naam ka koi nahi', 'koi aur', 'not the owner', 'this is not', "i'm not", 'i am not', 'no one by that name', 'yahan aisa koi nahi'],
    ownerAway: ['owner nahi hai', 'malik nahi hai', 'seth nahi hai', 'bahar gaye', 'bahar hain', 'ghar gaye', 'dukaan pe nahi',
      'dukan pe nahi', 'not here', 'not in the shop', 'not at the shop', 'he is out', 'she is out', 'gone out', 'out of station',
      'baad mein aayenge', 'main unka beta', 'main unki beti', 'main staff', 'staff hoon', 'unka bhai'],
    vague: ['few more', 'a few', 'some more', 'a little more', 'thoda zyada', 'thode zyada', 'thoda aur', 'thode aur', 'kuch zyada',
      'zyada bhej', 'jyada bhej', 'more than last', 'thoda', 'thode', 'kuch', 'some', 'jitna chahiye', 'aapke hisaab se'],
    sameAsLast: ['same as last', 'same as before', 'last time wala', 'pichhli baar jitna', 'pichli baar jitna', 'pichhli baar wala',
      'same order', 'repeat order', 'repeat last', 'jaisa pichhli baar', 'last order jaisa'],
    acceptSuggestion: ['jo aapne bola', 'jo bola', 'jo bataya', 'vahi bhej do', 'wahi bhej do', 'as you said', 'what you said', 'suggested', 'sab bhej do',
      'all of them', 'send all', 'sab daal do', 'sab add', 'wahi theek hai', 'baaki theek', 'baki theek', 'baaki sab theek',
      'rest is fine', 'rest is ok', 'rest same'],
    price: ['price', 'rate', 'cost', 'mrp', 'kitne ka', 'kitne ki', 'kitne ke', 'kitna padega', 'daam', 'kimat', 'keemat', 'how much is',
      'how much does', 'how much for', 'what is the price', 'margin'],
    stockQ: ['stock hai', 'stock me hai', 'stock mein hai', 'available hai', 'milega', 'mil jayega', 'is it available', 'in stock',
      'do you have', 'available', 'hai kya'],
    // "Parachute ka stock kam hai": the shopkeeper's OWN stock is low, so they need it. Not a question
    // about whether we have it.
    needsStock: ['stock kam', 'stock thoda kam', 'stock bahut kam', 'stock khatam', 'stock low', 'kam ho gaya', 'kam pad gaya', 'kam ho raha', 'khatam ho gaya', 'khatam ho gayi', 'khatam hone wala', 'khatam hone wali', 'khatam ho raha',
      'khatam ho rahi', 'nahi bacha', 'nahi bachi', 'khali ho gaya', 'running low', 'ran out', 'run out', 'finished', 'over ho gaya'],
    total: ['total', 'kitna hua', 'kul kitna', 'bill kitna', 'kitne ka hua', 'kitne ki hui', 'bill amount', 'order value', 'what is the total'],
    delivery: ['delivery', 'delivered', 'deliver', 'kab aayega', 'kab aayegi', 'kab tak', 'kab milega', 'when will it come', 'when will it arrive', 'dispatch'],
    credit: ['credit', 'udhaar', 'udhar', 'payment', 'paise baad', 'pay later', 'baad mein paisa', 'due date'],
    whoAreYou: ['who is this', 'who are you', 'aap kaun', 'kaun bol', 'kaun ho', 'robot', 'bot', 'machine', 'computer', 'ai ho',
      'are you human', 'real person ho', 'insaan ho', 'recorded'],
    sizes: ['which sizes', 'what sizes', 'sizes', 'kaunse size', 'kaun se size', 'size kya', 'kitne size', 'which packs', 'pack size'],
    competitor: ['dabur', 'bajaj', 'emami', 'fortune', 'dhara', 'navratna', 'patanjali', 'keo karpin', 'fogg', 'axe', 'quaker', 'kellogg',
      'sundrop', 'gemini oil', 'competitor', 'dusri company', 'doosri company', 'other company', 'scheme chal rahi', 'offer chal raha',
      'free de rahe', 'promotion', 'bonus de rahe', 'extra de raha', 'extra de rahe'],
    remove: ['remove', 'hata do', 'hatao', 'hata dijiye', 'nikal do', 'nikalo', 'mat bhejo', 'drop', 'delete', 'cancel this'],
    cancelOrder: ['cancel order', 'cancel the order', 'order cancel', 'cancel everything', 'sab cancel', 'pura cancel', 'poora cancel',
      'kuch mat bhejo', 'cancel all'],
    repeat: ['repeat', 'say again', 'say that again', 'dobara bolo', 'phir se bolo', 'fir se bolo', 'kya bola', 'kya kaha', 'samjha nahi',
      'samajh nahi aaya', 'pardon', 'sorry what', 'again please'],
    greeting: ['hello', 'hi', 'namaste', 'namaskar', 'vanakkam', 'hallo'],
    // Sales questions a shopkeeper asks a good salesperson (answered from their own purchase history):
    // "what should I take?" -> what is due now
    advice: ['kya lena chahiye', 'kya kya lena', 'kya mangau', 'kya mangaun', 'kya mangwau', 'kya order karu', 'kya order karun',
      'what should i order', 'what should i buy', 'what should i take', 'what do you suggest', 'what do you recommend', 'suggest karo',
      'suggest kijiye', 'recommend', 'aap batao', 'aap bataiye', 'aap hi batao', 'mere liye kya', 'kya chahiye mujhe', 'kya khatam',
      'kya bhejna chahiye', 'what is due', 'kya due hai'],
    // "what did I buy last time?" -> their last order
    history: ['pichli baar kya', 'pichhli baar kya', 'last time kya', 'what did i buy', 'what did i order', 'what did i take', 'my last order',
      'last order kya', 'kya liya tha', 'kya mangaya tha', 'kya manga tha', 'kya liya the', 'previous order', 'pichla order', 'pichhla order',
      'last time what', 'what i bought', 'mera last order'],
    // "what else do you have?" -> the brands, then one product picked for this shop
    catalog: ['aur kya hai', 'kya kya hai', 'what products', 'which products',
      'what else do you have', 'what do you have', 'products batao', 'kaun kaun se', 'kaunse product',
      'aur kya milega', 'kya kya milta'],
    // "What sells most around here?" -> answered from what other shops in the same city buy.
    areaBest: ['zyada bik', 'jyada bik', 'sabse zyada', 'sabse jyada', 'kya bik raha', 'kya chal raha', 'kya chalta', 'kya bikta', 'best seller', 'best selling',
      'top selling', 'fast moving', 'what sells', 'what is selling', "what's selling", 'selling most', 'sells most', 'popular', 'mere area', 'is area', 'hamare area',
      'aas paas', 'aaspaas', 'dusre dukan', 'doosre dukan', 'baaki dukan', 'baki dukan', 'other shops'],
    // "Anything new?" -> products shops like this one buy and this one has never stocked.
    whatsNew: ['naya kya', 'kya naya', 'kuch naya', 'naya hai', 'naya aaya', 'nayi cheez', 'new product', 'new products', 'what is new', "what's new", 'whats new',
      'anything new', 'new launch', 'launch'],
    // Money or sales are tight: offer a smaller lot once, note it for the sales team.
    noMoney: ['paise nahi', 'paisa nahi', 'paise nahin', 'paisa nahin', 'cash nahi', 'paise ki dikkat', 'paise kam', 'budget nahi', 'no money', 'no cash',
      'sale nahi', 'bikri nahi', 'bikri kam', 'dhandha kam', 'dhandha manda', 'dhanda manda', 'mandi hai', 'business slow', 'sales slow', 'sales are slow',
      'maal nahi bik', 'nahi bik raha', 'nahi bikta', 'not selling'],
    // "Confirm kar do" / "place the order": the shopkeeper wants the order finished (not "yes, more").
    placeOrder: ['confirm', 'confirmed', 'place the order', 'place order', 'book the order', 'order pakka', 'pakka kar', 'final kar'],
    // "else" in a conditional quantity: "rate kam karoge toh 20, warna 10"
    otherwise: ['warna', 'varna', 'nahi to', 'nahi toh', 'otherwise', 'else', 'or else'],
  };

  // "Speak in Tamil" etc. -> switch the call language. Key = our language code.
  const SWITCH = {
    en: ['english', 'in english', 'speak english', 'english please', 'english mein', 'angrezi', 'angrezi mein', 'hindi nahi aati'],
    hi: ['hindi', 'in hindi', 'speak hindi', 'hindi mein', 'hindi please', 'हिंदी'],
    ta: ['tamil', 'in tamil', 'tamil please', 'tamil la', 'தமிழ்'],
    te: ['telugu', 'in telugu', 'telugu please', 'తెలుగు'],
    kn: ['kannada', 'in kannada', 'kannada please', 'ಕನ್ನಡ'],
    ml: ['malayalam', 'in malayalam', 'malayalam please', 'മലയാളം'],
    mr: ['marathi', 'in marathi', 'marathi please', 'मराठी'],
    gu: ['gujarati', 'in gujarati', 'gujarati please', 'ગુજરાતી'],
    bn: ['bengali', 'bangla', 'in bengali', 'bangla please', 'বাংলা'],
    or: ['odia', 'oriya', 'in odia', 'odia please', 'ଓଡ଼ିଆ'],
    as: ['assamese', 'axomiya', 'in assamese', 'অসমীয়া'],
  };

  // Number words -> numbers (English + Hinglish). Digits like "10" are read directly.
  const NUMBERS = {
    one: 1, ek: 1, two: 2, do: 2, three: 3, teen: 3, four: 4, char: 4, chaar: 4, five: 5, paanch: 5, panch: 5, six: 6, chhe: 6, chhah: 6,
    seven: 7, saat: 7, eight: 8, aath: 8, nine: 9, nau: 9, ten: 10, das: 10, dus: 10, eleven: 11, gyarah: 11, twelve: 12, barah: 12,
    baarah: 12, thirteen: 13, terah: 13, fourteen: 14, chaudah: 14, fifteen: 15, pandrah: 15, pandra: 15, sixteen: 16, solah: 16,
    seventeen: 17, satrah: 17, eighteen: 18, atharah: 18, nineteen: 19, unnis: 19, twenty: 20, bees: 20, bis: 20, 'twenty five': 25,
    pachees: 25, pachchis: 25, thirty: 30, tees: 30, forty: 40, chalis: 40, chaalis: 40, fifty: 50, pachas: 50, pachaas: 50,
    sixty: 60, saath: 60, hundred: 100, sau: 100, 'ek sau': 100, dozen: 12, darjan: 12, 'half dozen': 6, 'aadha darjan': 6,
  };
  // "do" (2) is also the Hindi verb "give" ("bhej do") and "saath" (60) also means "with";
  // these two only count as numbers when a unit or product word follows them.
  const AMBIGUOUS_NUMBER_WORDS = new Set(['do', 'saath', 'दो', 'साठ']);

  // Units the retailer may say. Only pieces are ordered; boxes are NOT converted (no box size in the data, CS07).
  const UNITS = {
    piece: ['piece', 'pieces', 'pc', 'pcs', 'peice', 'unit', 'units', 'nag', 'packet', 'packets', 'pack', 'packs', 'bottle', 'bottles',
      'botal', 'pouch', 'pouches', 'jar', 'jars', 'sachet', 'sachets', 'tube', 'tubes', 'can', 'cans', 'dabbi', 'qty'],
    box: ['box', 'boxes', 'dabba', 'dabbe', 'dibba', 'dibbe', 'carton', 'cartons', 'case', 'cases', 'peti', 'petiyan', 'crate', 'crates', 'patti'],
    dozen: ['dozen', 'dozens', 'darjan', 'darzan', 'dozan'],
    litre: ['litre', 'litres', 'liter', 'liters', 'ltr', 'ltrs', 'l', 'lit', 'litar', 'leter'],
    ml: ['ml', 'mls', 'mili', 'milli'],
    kg: ['kg', 'kgs', 'kilo', 'kilos'],
    g: ['g', 'gm', 'gms', 'gram', 'grams', 'gramme'],
  };

  // Product words, including common mis-spellings and Hindi names (nariyal tel = coconut oil).
  // brand -> Product_Master.Brand, line -> part of Product_Name, category -> Product_Master.Category.
  const PRODUCT_WORDS = {
    brand: {
      parachute: 'Parachute', parashoot: 'Parachute', parachut: 'Parachute', paracute: 'Parachute', parasoot: 'Parachute', parasut: 'Parachute',
      saffola: 'Saffola', safola: 'Saffola', safolla: 'Saffola', saffolla: 'Saffola', livon: 'Livon', leevon: 'Livon', livan: 'Livon',
      nihar: 'Nihar', nihaar: 'Nihar', setwet: 'Set Wet', 'set wet': 'Set Wet', 'sett wet': 'Set Wet',
    },
    // product-line hints: matched against Product_Name (lower case)
    line: {
      gold: 'gold', active: 'active', oats: 'oats', oat: 'oats', masala: 'masala', honey: 'honey', shahad: 'honey', 'peanut butter': 'peanut',
      peanut: 'peanut', jasmine: 'jasmine', chameli: 'jasmine', 'aloe vera': 'aloe', aloe: 'aloe', 'hair cream': 'cream', cream: 'cream',
      serum: 'serum', gel: 'gel', 'hair gel': 'gel', deo: 'deodorant', deodorant: 'deodorant', spray: 'deodorant', naturals: 'naturals',
      advansed: 'advansed', advanced: 'advansed',
    },
    // category hints: matched against Category (lower case)
    category: {
      'coconut oil': 'coconut oil', 'nariyal tel': 'coconut oil', 'nariyal ka tel': 'coconut oil', nariyal: 'coconut oil', naariyal: 'coconut oil',
      'edible oil': 'edible oil', 'cooking oil': 'edible oil', 'khane ka tel': 'edible oil', refined: 'edible oil',
      'hair oil': 'coconut oil',
    },
    small: ['small', 'smaller', 'smallest', 'mini', 'chhota', 'chhoti', 'chhote', 'chota', 'choti', 'chote'],
    large: ['big', 'bigger', 'biggest', 'large', 'jumbo', 'bada', 'badi', 'bade', 'bara', 'bari'],
    half: ['aadha', 'adha', 'half'],
  };

  // Words that split one sentence into separate order lines ("Parachute 10 aur Saffola 5").
  const JOINERS = ['aur', 'and', 'also', 'plus', 'phir', 'saath mein', 'along with', 'tatha', 'evam'];

  // Time words used when a retailer says when to call back ("kal shaam ko").
  const TIME_WORDS = {
    tomorrow: ['tomorrow', 'kal'], morning: ['morning', 'subah', 'savere'], afternoon: ['afternoon', 'dopahar', 'dophar'],
    evening: ['evening', 'shaam', 'sham'], night: ['night', 'raat'], after: ['after', 'baad', 'ke baad'],
  };

  return { WORDS, SWITCH, NUMBERS, AMBIGUOUS_NUMBER_WORDS, UNITS, PRODUCT_WORDS, JOINERS, TIME_WORDS };
});
