//! CLDR cardinal plural categories for integers, for every language the launcher ships.
//! Unknown languages use the English rule. Rules: https://www.unicode.org/cldr/charts/latest/supplemental/language_plural_rules.html

pub fn category(language: &str, n: i64) -> &'static str {
    let base = language.split(['-', '_']).next().unwrap_or("en").to_ascii_lowercase();
    let n = n.unsigned_abs();
    let (m10, m100) = (n % 10, n % 100);
    match base.as_str() {
        // No plural forms.
        "ja" | "ko" | "zh" | "vi" | "th" | "id" | "ms" => "other",
        // East Slavic.
        "ru" | "uk" | "be" => {
            if m10 == 1 && m100 != 11 {
                "one"
            } else if (2..=4).contains(&m10) && !(12..=14).contains(&m100) {
                "few"
            } else {
                "many"
            }
        }
        "pl" => {
            if n == 1 {
                "one"
            } else if (2..=4).contains(&m10) && !(12..=14).contains(&m100) {
                "few"
            } else {
                "many"
            }
        }
        "cs" | "sk" => match n {
            1 => "one",
            2..=4 => "few",
            _ => "other",
        },
        // 0 and 1 are singular; large round numbers ("1 000 000 de") use "many".
        "fr" | "pt" => {
            if n <= 1 {
                "one"
            } else if n != 0 && n % 1_000_000 == 0 {
                "many"
            } else {
                "other"
            }
        }
        "es" | "it" => {
            if n == 1 {
                "one"
            } else if n != 0 && n % 1_000_000 == 0 {
                "many"
            } else {
                "other"
            }
        }
        "ar" => match (n, m100) {
            (0, _) => "zero",
            (1, _) => "one",
            (2, _) => "two",
            (_, 3..=10) => "few",
            (_, 11..=99) => "many",
            _ => "other",
        },
        // en, de, fi, nl, sv, tr, da, nb, et, hu …
        _ => {
            if n == 1 {
                "one"
            } else {
                "other"
            }
        }
    }
}

/// The categories a translation into `language` must provide (besides `other`), for the catalog checker.
pub fn required(language: &str) -> &'static [&'static str] {
    let base = language.split(['-', '_']).next().unwrap_or("en");
    match base {
        "ja" | "ko" | "zh" | "vi" | "th" | "id" | "ms" => &[],
        "ru" | "uk" | "be" | "pl" => &["one", "few", "many"],
        "cs" | "sk" => &["one", "few"],
        "ar" => &["zero", "one", "two", "few", "many"],
        _ => &["one"],
    }
}

#[cfg(test)]
mod tests {
    use super::category;

    #[test]
    fn slavic() {
        let words: Vec<_> = [1, 2, 5, 11, 12, 21, 22, 25, 101, 111].iter().map(|&n| category("ru", n)).collect();
        assert_eq!(words, ["one", "few", "many", "many", "many", "one", "few", "many", "one", "many"]);
        assert_eq!(category("pl", 22), "few");
        assert_eq!(category("pl", 21), "many");
    }

    #[test]
    fn others() {
        assert_eq!(category("en", 1), "one");
        assert_eq!(category("en", 0), "other");
        assert_eq!(category("fr", 0), "one");
        assert_eq!(category("pt-BR", 1), "one");
        assert_eq!(category("zh-Hans", 1), "other");
        assert_eq!(category("fi", 1), "one");
    }
}
