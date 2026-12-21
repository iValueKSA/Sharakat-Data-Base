// One shared helper for every sentence that counts things in Arabic (standing rule, 2026-12-20).
// Twin of app/arabic_count.py: the same forms and the same rules.
//   0      → «0 فرصة»
//   1      → «فرصة واحدة»
//   2      → «فرصتان»
//   3–10   → «N فرص»
//   11+    → «N فرصة»
// adj (optional) = [one, two, plural], for example ["متاحة", "متاحتان", "متاحة"] for «فرصة متاحة».
// numeral (optional) replaces the digits, for example a formatted number such as "1,234".
(function () {
  const FORMS = {
    "فرصة": ["فرصة واحدة", "فرصتان", "فرص", "فرصة"],
    "عنصر": ["عنصر واحد", "عنصران", "عناصر", "عنصراً"],
    "يوم": ["يوم واحد", "يومان", "أيام", "يوماً"],
    "قطاع": ["قطاع واحد", "قطاعان", "قطاعات", "قطاعاً"],
    "مستخدم": ["مستخدم واحد", "مستخدمان", "مستخدمين", "مستخدماً"],
    "مصدر": ["مصدر واحد", "مصدران", "مصادر", "مصدراً"],
    "ركيزة": ["ركيزة واحدة", "ركيزتان", "ركائز", "ركيزة"],
    "هدف": ["هدف واحد", "هدفان", "أهداف", "هدفاً"],
    "ممكّن": ["ممكّن واحد", "ممكّنان", "ممكّنات", "ممكّناً"],
    "مرة": ["مرة واحدة", "مرتان", "مرات", "مرة"],
    "محاولة": ["محاولة واحدة", "محاولتان", "محاولات", "محاولة"],
    "بند": ["بند واحد", "بندان", "بنود", "بنداً"],
    "دور": ["دور واحد", "دوران", "أدوار", "دوراً"],
  };
  const SINGULAR = { "فرصة": "فرصة", "عنصر": "عنصر", "يوم": "يوم", "قطاع": "قطاع", "مستخدم": "مستخدم", "مصدر": "مصدر", "ركيزة": "ركيزة", "مرة": "مرة", "محاولة": "محاولة", "هدف": "هدف", "ممكّن": "ممكّن", "بند": "بند", "دور": "دور" };
  function adjective(adj, index) { return adj && adj[index] ? " " + adj[index] : ""; }
  function countedNoun(n, noun, adj, numeral) {
    if (!FORMS[noun]) throw new Error("unknown counted noun: " + noun);
    const count = Math.trunc(Number(n) || 0);
    const [one, two, few, many] = FORMS[noun];
    if (count === 0) return `${numeral ?? 0} ${SINGULAR[noun]}${adjective(adj, 2)}`;
    if (count === 1) return `${one}${adjective(adj, 0)}`;
    if (count === 2) return `${two}${adjective(adj, 1)}`;
    const text = numeral ?? String(count);
    if (count <= 10) return `${text} ${few}${adjective(adj, 2)}`;
    return `${text} ${many}${adjective(adj, 2)}`;
  }
  window.countedNoun = countedNoun;
})();
