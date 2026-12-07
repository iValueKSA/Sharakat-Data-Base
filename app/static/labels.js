/* Central Arabic label map for every code the UI shows (plain language for non-technical readers).
 * ahdaLabel(kind, value) never returns a raw code: an unknown value gets a neutral Arabic fallback.
 * The maps below are plain JSON between the markers so tests can verify coverage.
 */
/* AHDA_LABEL_MAPS_BEGIN */
const AHDA_LABEL_MAPS = {
  "opportunity_kind": {
    "tender": "منافسة",
    "open": "فرصة ترويجية",
    "uncertain": "قيد التحقق"
  },
  "job_status": {
    "SUCCESS": "تمت بنجاح",
    "FAILED": "فشلت",
    "BLOCKED": "المصدر منع الوصول",
    "WARNING": "تمت مع ملاحظات",
    "INCOMPLETE_COLLECTION_WARNING": "بيانات ناقصة",
    "PARSER_WARNING": "تعذّرت قراءة جزء من البيانات",
    "PARSER_BROKEN": "تعذّرت قراءة صفحة المصدر",
    "RECONCILIATION_GUARD_WARNING": "تغيّر كبير بانتظار التأكيد",
    "DATASET_RECONCILIATION_WARNING": "تغيّر كبير بانتظار التأكيد",
    "RECONCILIATION_SCOPE_WARNING": "تغيّر نطاق المصدر بانتظار التأكيد",
    "SKIPPED_ALREADY_RUNNING": "تُخطّيت لأن مزامنة أخرى جارية",
    "ABANDONED": "توقفت قبل اكتمالها",
    "CANCELLED": "أُلغيت",
    "RUNNING": "جارية الآن",
    "QUEUED": "بانتظار التشغيل",
    "RETRYING": "إعادة المحاولة",
    "RATE_LIMITED": "المصدر طلب الإبطاء",
    "TIMEOUT": "انتهت المهلة",
    "SOURCE_FAILED": "تعذّر تحديث المصدر",
    "SOURCE_WARNING": "ملاحظة على المصدر"
  },
  "job_state": {
    "COMPLETED": "اكتملت",
    "COMPLETED_WITH_WARNINGS": "اكتملت مع ملاحظات",
    "FAILED": "فشلت",
    "ABANDONED": "توقفت قبل اكتمالها",
    "SKIPPED_ALREADY_RUNNING": "تُخطّيت لأن مزامنة أخرى جارية",
    "RUNNING": "جارية الآن",
    "QUEUED": "بانتظار التشغيل"
  },
  "trigger_type": {
    "scheduled": "مجدولة تلقائيًا",
    "manual": "يدوية",
    "retry": "إعادة محاولة"
  },
  "source_status": {
    "HEALTHY": "يعمل بشكل طبيعي",
    "WARNING": "يحتاج إلى متابعة",
    "FAILED": "فشلت آخر مزامنة",
    "BLOCKED": "المصدر منع الوصول",
    "UNKNOWN": "لم تُعرف الحالة بعد",
    "NEVER_SYNCED": "لم تتم المزامنة بعد",
    "INCOMPLETE_COLLECTION_WARNING": "بيانات ناقصة",
    "RECONCILIATION_GUARD_WARNING": "تغيّر كبير بانتظار التأكيد",
    "DATASET_RECONCILIATION_WARNING": "تغيّر كبير بانتظار التأكيد",
    "RECONCILIATION_SCOPE_WARNING": "تغيّر نطاق المصدر بانتظار التأكيد",
    "PARSER_WARNING": "تعذّرت قراءة جزء من البيانات",
    "PARSER_BROKEN": "تعذّرت قراءة صفحة المصدر",
    "RATE_LIMITED": "المصدر طلب الإبطاء",
    "DISABLED": "متوقف"
  },
  "freshness": {
    "FRESH": "حديثة",
    "AGING": "تحتاج إلى تحديث قريبًا",
    "STALE": "قديمة",
    "UNKNOWN": "غير معروفة",
    "STATIC_OK": "مرجع ثابت ضمن موعده",
    "LIMITED_SOURCE_OK": "ضمن ما يتيحه المصدر",
    "MANUAL_REVIEW_DUE": "حان موعد المراجعة اليدوية"
  },
  "freshness_explain": {
    "FRESH": "تم التحقق من المصدر بنجاح في الموعد المتوقع.",
    "AGING": "تأخر آخر تحقق ناجح عن موعده؛ ستُحاول المنصة مجددًا.",
    "STALE": "مضى وقت طويل على آخر تحقق ناجح؛ قد لا تكون البيانات محدّثة.",
    "UNKNOWN": "المصدر متوقف أو لم يُفحص بعد.",
    "STATIC_OK": "مرجع ثابت تمت مراجعته ضمن موعده.",
    "LIMITED_SOURCE_OK": "تم التحقق من الصفحات العامة المتاحة لهذا المصدر.",
    "MANUAL_REVIEW_DUE": "حان موعد مراجعة يدوية لهذا المصدر."
  },
  "coverage": {
    "COMPLETE_PUBLIC_SOURCE": "مكتملة من المصدر العام",
    "COMPLETE_FOR_DEFINED_SCOPE": "مكتملة ضمن النطاق المحدد",
    "PUBLIC_COVERAGE_LIMITED": "المصدر يتيح بيانات محدودة",
    "PRIVATE_API_REQUIRED": "تتطلب صلاحية خاصة",
    "AUTHENTICATED_SOURCE_REQUIRED": "يتطلب تسجيل دخول",
    "PARTIAL_OFFICIAL_COVERAGE": "تغطية رسمية جزئية",
    "PUBLIC_COMPLETE_FOR_ENUMERATED_PIPELINE": "مكتملة لقائمة المشروعات المعلنة",
    "NEEDS_SETUP": "بحاجة لإعداد",
    "UNKNOWN_COVERAGE": "غير محددة"
  },
  "source_type": {
    "structured_opportunity_platform": "منصة فرص رسمية",
    "local_opportunity_platform": "منصة فرص محلية",
    "unstructured_opportunity_publisher": "جهة تنشر فرصًا في صفحاتها",
    "national_opportunity_platform": "منصة وطنية",
    "announcement_driven_local_source": "إعلانات جهة محلية",
    "industrial_spatial_opportunity_source": "مدن ومناطق صناعية",
    "ppp_privatisation_pipeline_source": "مشروعات الشراكة والتخصيص",
    "real_estate_investment_and_partnership_source": "استثمار عقاري وشراكات",
    "national_value_chain_investment_source": "منصة القطاع الخاص",
    "waste_sector_investment_source": "فرص قطاع النفايات",
    "official_company_site_and_location_reference": "موقع شركة ومرجع مواقع",
    "official_public_investment_opportunity_platform": "منصة فرص استثمارية رسمية",
    "official_public_mining_bid_catalog": "منافسات تعدينية رسمية",
    "official": "مصدر رسمي"
  },
  "operational_type": {
    "A.DYNAMIC_STRUCTURED_API": "بيانات منظّمة تُقرأ آليًا",
    "A.DYNAMIC_STRUCTURED_HTML": "صفحات منظّمة تُقرأ آليًا",
    "B.DYNAMIC_WEB_LISTING": "قائمة فرص على موقع المصدر",
    "C.PERIODIC_DOCUMENT_SOURCE": "وثائق تُنشر دوريًا",
    "D.STATIC_REFERENCE": "مرجع ثابت",
    "D.STATIC_REFERENCE_SOURCE": "مرجع ثابت",
    "E.EVENT_DRIVEN_SOURCE": "إعلانات عند الحاجة",
    "F.LIMITED_PUBLIC_COVERAGE": "صفحات عامة محدودة",
    "G.AUTHENTICATED_SOURCE": "يتطلب تسجيل دخول",
    "G.MANUAL_OR_SEMI_MANUAL_SOURCE": "يُحدَّث يدويًا أو شبه يدوي",
    "H.OTHER_EXPLICIT_MODEL": "نموذج نشر خاص"
  },
  "owner": {
    "Municipality": "أمانة / بلدية",
    "municipality": "أمانة / بلدية",
    "MUNICIPALITY": "أمانة / بلدية",
    "Ministry": "وزارة",
    "ministry": "وزارة",
    "MINISTRY": "وزارة",
    "Development Authority": "هيئة تطوير",
    "development_authority": "هيئة تطوير",
    "University": "جامعة",
    "university": "جامعة",
    "Royal Commission": "هيئة ملكية",
    "royal_commission": "هيئة ملكية",
    "Government Company": "شركة حكومية",
    "government_company": "شركة حكومية",
    "Private": "قطاع خاص",
    "private": "قطاع خاص"
  },
  "location": {
    "Al Ahsa": "الأحساء",
    "Al-Ahsa": "الأحساء",
    "Alahsa": "الأحساء",
    "Municipality": "نطاق الأمانة / البلدية",
    "Sharqia": "المنطقة الشرقية",
    "Eastern province": "المنطقة الشرقية",
    "Eastern Province": "المنطقة الشرقية",
    "Eastren": "المنطقة الشرقية"
  },
  "access_level": {
    "DIRECT_DOWNLOAD": "تحميل مباشر",
    "PURCHASE_REQUIRED": "يتطلب الشراء",
    "OFFICIAL_PAGE_ONLY": "الصفحة الرسمية فقط",
    "NONE": "غير متحقق"
  },
  "document_type": {
    "TERMS_AND_CONDITIONS_BOOKLET": "كراسة الشروط والمواصفات",
    "TERMS_AND_SPECIFICATIONS_BOOKLET": "كراسة الشروط والمواصفات",
    "DRAFT_CONTRACT": "مسودة العقد",
    "APPLICATION_FORM": "نموذج التقديم",
    "TECHNICAL_SPECIFICATIONS": "المواصفات الفنية",
    "TECHNICAL_ATTACHMENT": "مرفق فني",
    "INVESTMENT_GUIDE": "دليل المستثمر",
    "INVESTMENT_BROCHURE": "دليل المستثمر",
    "OFFICIAL_DRAWINGS": "الرسومات الرسمية",
    "OFFICIAL_DRAWINGS_OR_SITE_PLAN": "مخطط أو رسومات رسمية",
    "SITE_PLAN": "مخطط الموقع",
    "SITE_MAP": "مخطط الموقع",
    "TENDER_SPECIFICATIONS": "مواصفات المنافسة",
    "GENERAL_ATTACHMENT": "مرفق رسمي",
    "OTHER_OFFICIAL_ATTACHMENT": "مرفق رسمي آخر",
    "UNKNOWN_DOCUMENT_TYPE": "نوع غير مؤكد"
  },
  "lifecycle_status": {
    "ACTIVE": "متاحة",
    "UNKNOWN": "غير محددة",
    "EXPIRED": "منتهية",
    "CLOSED": "مغلقة",
    "CANCELLED": "ملغاة",
    "AWARDED": "تمت الترسية",
    "DELETED_FROM_SOURCE": "أزيلت من المصدر",
    "REMOVED_FROM_SOURCE": "أزيلت من المصدر"
  },
  "link_health": {
    "VALID": "رابط متحقق",
    "REDIRECTED_VALID": "رابط متحقق بعد التحويل",
    "UNVERIFIED": "لم يُتحقق من الرابط بعد",
    "GENERIC_SOURCE_PAGE": "رابط لصفحة عامة في المصدر",
    "MISSING": "لا يوجد رابط",
    "INVALID": "الرابط لا يعمل",
    "UNAVAILABLE_CONFIRMED": "الصفحة لم تعد متاحة",
    "TEMPORARILY_UNVERIFIABLE": "تعذّر التحقق مؤقتًا"
  },
  "opportunity_status": {
    "متاحة": "متاحة", "Announced": "متاحة", "ANNOUNCED": "متاحة", "PUBLISHED": "متاحة", "منشورة": "متاحة",
    "AVAILABLE": "متاحة", "ACTIVE": "متاحة", "INACTIVE": "غير نشطة",
    "EXPIRED": "منتهية", "منتهية": "منتهية", "منتهي": "منتهية", "CLOSED": "مغلقة", "مغلقة": "مغلقة",
    "CANCELLED": "ملغاة", "ملغاة": "ملغاة", "ملغي": "ملغاة", "AWARDED": "تمت الترسية", "تمت الترسية": "تمت الترسية",
    "تم الترسية": "تمت الترسية", "تمت_الترسية": "تمت الترسية", "REMOVED": "أزيلت من المصدر",
    "REMOVED_FROM_SOURCE": "أزيلت من المصدر", "DELETED_FROM_SOURCE": "محذوفة من المصدر",
    "Deleted": "محذوفة من المصدر", "DELETED": "محذوفة من المصدر", "محذوفة من المصدر": "محذوفة من المصدر",
    "NOT_LISTED_AT_SOURCE": "لم تعد معروضة على منصة فرص", "لم تعد معروضة على منصة فرص": "لم تعد معروضة على منصة فرص",
    "أزيلت من المصدر": "أزيلت من المصدر", "أزيلت_من_المصدر": "أزيلت من المصدر",
    "UNKNOWN": "تحتاج مراجعة", "Unknown": "تحتاج مراجعة", "unknown": "تحتاج مراجعة",
    "حالة غير معروفة": "تحتاج مراجعة", "غير محددة": "متاحة", "قيد مراجعة الحالة": "قيد مراجعة الحالة"
  },
  "alert_status": {
    "OPEN": "مفتوح", "ACKNOWLEDGED": "تم الاطلاع", "RESOLVED": "تمت المعالجة", "INFO": "للعلم"
  },
  "job_message": {
    "SUCCESS": "تم التحديث دون ملاحظات.",
    "WARNING": "تم التحديث مع ملاحظات؛ راجع حالة المصدر.",
    "FAILED": "لم يكتمل التحديث بسبب خطأ في الاتصال أو في قراءة الصفحة.",
    "BLOCKED": "رفض موقع المصدر الوصول الآلي في هذه المحاولة.",
    "INCOMPLETE_COLLECTION_WARNING": "لم تُقرأ كل صفحات المصدر؛ قد تكون البيانات ناقصة.",
    "PARSER_WARNING": "تعذّرت قراءة بعض الحقول من صفحة المصدر.",
    "PARSER_BROKEN": "تغيّر شكل صفحة المصدر وتعذّرت قراءتها.",
    "RECONCILIATION_GUARD_WARNING": "تغيّر عدد الفرص كثيرًا؛ لم تُعتمد الإزالات حتى يؤكدها مسؤول.",
    "DATASET_RECONCILIATION_WARNING": "تغيّر عدد الفرص كثيرًا؛ لم تُعتمد الإزالات حتى يؤكدها مسؤول.",
    "SKIPPED_ALREADY_RUNNING": "لم تبدأ لأن تحديثًا آخر لهذا المصدر كان جاريًا.",
    "ABANDONED": "توقفت قبل اكتمالها (أُعيد تشغيل المنصة أو انقطع التشغيل).",
    "RUNNING": "التحديث جارٍ الآن.",
    "QUEUED": "بانتظار دورها في التشغيل.",
    "RETRYING": "ستُعاد المحاولة تلقائيًا.",
    "RATE_LIMITED": "طلب المصدر تقليل سرعة الطلبات؛ ستُعاد المحاولة لاحقًا.",
    "TIMEOUT": "لم يرد المصدر خلال المهلة المحددة.",
    "RECONCILIATION_SCOPE_WARNING": "تغيّر نطاق ما يعرضه المصدر؛ لم تُعتمد الإزالات حتى يؤكدها مسؤول.",
    "CANCELLED": "أُلغيت هذه المحاولة قبل بدئها أو أثناءها.",
    "SOURCE_FAILED": "تعذّر تحديث المصدر.",
    "SOURCE_WARNING": "تم التحديث مع ملاحظة على المصدر."
  },
  "api_message": {
    "Insufficient permissions": "هذه الصفحة أو العملية غير متاحة لصلاحيتك.",
    "Authentication required": "يلزم تسجيل الدخول.",
    "Authentication required for review decisions": "يلزم تسجيل الدخول لاتخاذ قرار المراجعة.",
    "Invalid credentials": "البريد الإلكتروني أو كلمة المرور غير صحيحة.",
    "Too many login attempts": "محاولات دخول كثيرة؛ حاول لاحقًا.",
    "Source not found": "المصدر غير موجود.",
    "Job not found": "عملية التحديث غير موجودة.",
    "User not found": "المستخدم غير موجود.",
    "User already exists": "المستخدم موجود مسبقًا.",
    "Alert not found": "التنبيه غير موجود.",
    "Document candidate not found": "الوثيقة غير موجودة.",
    "Document collection run not found": "عملية جمع الوثائق غير موجودة.",
    "Explicit confirmation is required": "يلزم تأكيد صريح لهذه العملية.",
    "Explicit confirmation is required to enable or disable a source": "يلزم تأكيد صريح لتفعيل المصدر أو إيقافه.",
    "Explicit confirmation is required for a large schedule change": "يلزم تأكيد صريح لتغيير كبير في الجدول.",
    "Only queued jobs can be cancelled": "لا يمكن إلغاء إلا التحديثات التي لم تبدأ.",
    "Job is not retryable": "لا يمكن إعادة محاولة هذا التحديث.",
    "Job is no longer queued": "بدأ هذا التحديث أو انتهى.",
    "Source writes are paused for maintenance": "التحديثات متوقفة مؤقتًا للصيانة.",
    "Cannot disable the active account": "لا يمكن إيقاف الحساب المستخدم حاليًا.",
    "Rate limit exceeded": "طلبات كثيرة؛ حاول بعد قليل.",
    "Request body too large": "حجم الطلب أكبر من المسموح."
  },
  "status_review_flag": {
    "STATUS_DEADLINE_CONFLICT": "الحالة لا تتفق مع الموعد النهائي"
  }
};
/* AHDA_LABEL_MAPS_END */

const AHDA_LABEL_FALLBACK = {
  job_status: "حالة غير معروفة", job_state: "حالة غير معروفة", trigger_type: "غير محدد",
  source_status: "لم تُعرف الحالة بعد", freshness: "غير معروفة", freshness_explain: "لا تتوفر معلومات كافية عن حداثة البيانات.",
  coverage: "غير محددة", source_type: "مصدر رسمي", operational_type: "غير محدد", owner: null, location: null,
  access_level: "غير متحقق", document_type: "نوع غير مؤكد", lifecycle_status: "غير محددة", link_health: "",
  status_review_flag: "تحتاج مراجعة", opportunity_status: "غير محدد", alert_status: "غير محدد",
  job_message: "انتهت المحاولة بحالة غير معروفة.", api_message: "تعذر إكمال الطلب."
};
const AHDA_UNMAPPED = new Set();

function ahdaLabel(kind, value) {
  if (value === null || value === undefined || value === "") return AHDA_LABEL_FALLBACK[kind] || "—";
  const mapped = (AHDA_LABEL_MAPS[kind] || {})[value];
  if (mapped !== undefined) return mapped;
  const text = String(value);
  // Free Arabic text (e.g. an owner name) is shown as is; a Latin code never is.
  if (!/[A-Za-z]/.test(text)) return text;
  if (!AHDA_UNMAPPED.has(`${kind}:${text}`)) { AHDA_UNMAPPED.add(`${kind}:${text}`); console.warn("Unmapped UI label", kind, text); }
  const fallback = AHDA_LABEL_FALLBACK[kind];
  return fallback === null || fallback === undefined ? "غير محدد" : fallback;
}
// Generic status: opportunity, sync result, source health, data freshness or alert state.
const AHDA_STATUS_KINDS = ["opportunity_status", "job_status", "job_state", "source_status", "freshness", "alert_status"];
function ahdaStatusLabel(value) {
  if (value === null || value === undefined || value === "") return "غير محدد";
  for (const kind of AHDA_STATUS_KINDS) {
    const mapped = AHDA_LABEL_MAPS[kind][value];
    if (mapped !== undefined) return mapped;
  }
  return ahdaLabel("opportunity_status", value);
}
window.ahdaLabel = ahdaLabel;
window.ahdaStatusLabel = ahdaStatusLabel;
