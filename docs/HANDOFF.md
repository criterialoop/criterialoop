# CriteriaLoop Studio · Geliştirme devri

Önce [ürün kararlarını ve kabul ölçütlerini](studio-decisions.md) okuyun. Buradaki belgeler uygulamayı geliştiren herkes için ortaktır. Kişisel çalışma notlarını ve araştırma durumunu ayrı, özel bir çalışma alanında tutun.

## Çalışma sınırları

- [Kurulum ve kullanım](studio.md) için boş bir çalışma alanı seçin. Yeni kullanıcı başlangıçta yalnızca kendi çalışmalarını ve açıkça eklediği arşivleri görür.
- [Vaka bankası](casebank.md), [plan ve onaylar](research.md), [kanıtlar](verified-runs.md) ve [maliyet kayıtları](costs.md) çalışma alanına aittir. Özel görevleri, yanıtları, oturumları ve eşleştirmeleri kaynak depoya koymayın.
- [Arşiv denetimi](archive-audit.md) ve [pilot incelemesi](calibration/README.md) geçmiş kayıtlara yazmadan çalışır. Eski bir çalışmayı doğrularken sabitlenmiş çekirdek sürümünü ve imajı kullanın. Doğrulamayı geçmek için kilitleri yenilemeyin.
- [Tasarım](design.md), [bütçe](budget.md) ve [güvenilirlik](reliability.md) araçlarını kayıtlı protokolle kullanın. Karar motoru değiştiğinde [doğrulama paketinin](validation.md) kaynak özetlerini kontrol edin. Özgün kanıtın denetimini devre dışı bırakmayın.
- Dışarı veri gönderen veya harcama doğuran her aşamada ilgili kullanıcı onayını koruyun. Yerel bir kontrolün geçmesi, veriyi gönderme veya harcama onayı sayılmaz.

## Yayın sırası

Geliştirme tamamlanana kadar mevcut dalda kalın. Son aşamada paylaşılabilir dosyaları yeni bir dala taşıyın. Özel commit geçmişini taşımadan `main` dalını temizleyin. Yayın öncesinde geçmişi, lisans kapsamını ve paketleri tekrar doğrulayın. Bu not dal açma, geçmişi yeniden yazma, push veya yayın izni vermez.

## Katkı öncesi kontrol

```sh
uv sync --locked --extra design --extra dev
.venv/bin/python -B -m pytest -p no:cacheprovider -q
.venv/bin/ruff check src tests
git diff --check
```

Örneklerde sentetik veri kullanın. Dağıtım öncesinde hazırlanan değişiklikleri, commit kimliklerini ve paket içeriklerini kontrol edin. [Lisans kapsamını](studio.md#tests-and-licensing) ayrıca inceleyin.
