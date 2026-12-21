"""Blinded Turkish review view. Technical JSON includes profile and run identities."""

HOLDS = {
    "sdd_checkpoint": "Kod öncesi dosyalar veya sonraki oturuma devir eksik. Müdahaleyi doğrula.",
    "incomplete": "Eksik koşular tamamlanmalı.",
    "references_failed": "Referans kontrolleri başarısız. Soruyu değiştirmeden puanlayıcıyı düzelt.",
    "references_unverified": "Referanslar bu değerlendirmede doğrulanmadı.",
    "small_sample": "Küçük örnek. Soru değişikliğinden önce aynı sürümde tekrar ekle.",
    "judge_truncation": "Hakem paketlerinde kısaltma işareti var. Gerekli kanıtın korunduğunu doğrula.",
    "evidence_review": "Körlük veya olay sırası kanıtını incele.",
    "missing_arm": "Planlanan karşılaştırma eksik.",
    "revision_limit": "Revizyon sınırına ulaşıldı. Yeni harcamadan önce kapsamı veya vaka seçimini gözden geçir.",
    "confirm_second_arm": "Soruyu değiştirmeden önce aynı vakayı ikinci kolda sına.",
}


def markdown(report):
    basis = (
        "Hakem öncesi deterministik puan" if report["basis"] == "deterministic" else "Ürün puanı"
    )
    lines = [
        f"## {report['study']} · {report['valid']}/{report['planned']} koşu",
        "",
        basis + ".",
        "",
    ]
    if "report_id" in report:
        lines.extend([f"Karar için rapor kimliği `{report['report_id']}`", ""])
    if report["archived"]:
        lines += ["Geriye dönük inceleme. Bu rapor ana koşuya izin vermez.", ""]
    profiles = {}
    arms = {}
    for t in report["tasks"]:
        lines.extend(
            [
                f"### {t['task']} · {t['label']}",
                "",
                t["reason"],
                "",
                "| Profil | Kol | n / plan | Ham ort. | Puan | Geçti | İhlal | Sınırlanan |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for c in report["cells"]:
            if c["task"] != t["task"]:
                continue
            key = tuple(c[k] for k in ("provider", "model", "effort", "mode"))
            profile = profiles.setdefault(key, len(profiles) + 1)
            arm = arms.setdefault(c["condition"], len(arms) + 1)
            role = " (kontrol)" if c["control"] else ""
            fields = [
                f"P{profile}{role}",
                f"K{arm}",
                f"{c['n']} / {c['planned']}",
                c["raw_mean"],
                c["mean"],
                c["passes"],
                c["violations"],
                c["capped"],
            ]
            lines.append("| " + " | ".join(str(x) if x is not None else "—" for x in fields) + " |")
        lines += ["", t["advice"], ""]
        if t["task_note"]:
            lines += [t["task_note"], ""]
        lines.extend("- " + HOLDS[k] for k in t["holds"])
        if t["repeat_deficit"]:
            lines.append(
                f"- Mevcut ana pilot hücrelerinde tekrar eşiğine ulaşmak için {t['repeat_deficit']} ek geçerli koşu gerekir."
            )
        lines.append("")
    return "\n".join(lines)
