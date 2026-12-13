"""Canonical public event categories and mappings from the former labels."""

HR = "الموارد البشرية والتوظيف"
DIGITAL = "الذكاء الاصطناعي والتحول الرقمي"
PARTNERSHIPS = "الشراكات"

LEGACY_CATEGORIES = {
    "تقنيات الموارد البشرية": HR,
    "استقطاب المواهب": HR,
    "التوظيف والمسار المهني": HR,
    "الجامعات والخريجون": HR,
    "الموارد البشرية": HR,
    "الذكاء الاصطناعي": DIGITAL,
    "التحول الرقمي": DIGITAL,
    "ريادة الأعمال": PARTNERSHIPS,
    "الشراكات": PARTNERSHIPS,
}

TOPICS = {
    HR: (
        r"hr[ -]?tech|human resources technolog|تقنيات الموارد البشرية|تكنولوجيا الموارد البشرية|"
        r"استقطاب المواهب|ادارة المواهب|talent acquisition|talent management|talent summit|"
        r"لقاءات القصيم|اسبوع المهنة|اسبوع المهن|career week|التوظيف|لقاءات وظيف|اليوم المهني|ايام المهن|ملتقى وظيف|معرض الوظائف|معرض التوظيف|معرض المهن|يوم المهنة|لقاء مهن|career fair|career guidance|career readiness|job fair|careers? (?:day|expo|forum)|recruitment|employment forum|hiring event|graduate recruitment|ملتقى المهن|الايام المهنية|الأيام المهنية|"
        r"معرض الخريجين|ملتقى الخريجين|خريجي الجامع|graduate (?:job|career|fair|expo)|university career|"
        r"الموارد البشرية|human resources|people analytics|future of work|مستقبل العمل|"
        r"human capital|human capability initiative|labor market conference|راس المال البشري|مبادره القدرات البشريه|القدرات البشرية|سوق العمل|recruitment technology"
    ),
    DIGITAL: (
        r"الذكاء الاصطناعي|الذكاء الصناعي|artificial intelligence|ai skills|مهارات الذكاء|deepfest|\bai (?:leadership|summit|forum|conference|symposium|hackathon|expo)\b|"
        r"التحول الرقمي|digital transformation|digital government forum|الحكومة الرقمية|cio summit|تقنيات المعلومات|information technolog|technology conference|ieee mecom|"
        r"digital innovation|technology expo|innovation (?:forum|summit|expo|conference)|معرض التقنيه|الابتكار التقني|ملتقى الابتكار|معرض التقنية|مؤتمر التقنية"
    ),
    PARTNERSHIPS: (
        r"ريادة الاعمال|ريادة الأعمال|entrepreneur|start[ -]?up (?:expo|forum|summit|conference)|ملتقى المنشآت|منتدى بيبان|"
        r"الشراكات|partnership forum|investment forum|future investment initiative|منتدى الاستثمار|مبادرة مستقبل الاستثمار|الفرص الاستثمارية|"
        r"business development (?:forum|summit)|business matchmaking|ملتقى التعاون|تطوير الاعمال|تطوير الأعمال"
    ),
}


def canonical_category(label, title=""):
    if "مبادرة القدرات البشرية" in title or "human capability initiative" in title.casefold():
        return HR
    return LEGACY_CATEGORIES.get(label, label if label in TOPICS else None)
