# CriteriaLoop · Sürüm planı

Planned work only. See [release notes](CHANGELOG.md) for implemented changes.

Sıra önceliği gösterir. Hedefler tarih taahhüdü içermez. Parantezlerdeki projeler tasarım referanslarıdır. Kurulum için gerekmez.

## 0.3.0 · Marka geçişi ve kurulum

- Ürün kimliği — Logo, komut satırı, Studio ve raporlar aynı adı kullanır.
- Organizasyon ve site — Motor, kurulum rehberi ve bağımsız araştırmalar tek sayfadan bulunur.
- Geriye uyumluluk — Geçmiş çalışmalar sabit motor sürümleriyle yeniden incelenebilir.
- GitHub Actions — Her değişiklikte kurulumu ve sentetik testleri model çağrısı yapmadan kontrol eder.

Çıkış koşulu — Temiz kurulum, geçmiş çalışma kontrolleri, ilk uzak CI çalışması ve yayımlanan bağlantılar doğrulanır.

## 0.4.0 · Karşılaştırma ve açıklanabilirlik

1. Pareto analizi — Başarı, süre ve maliyet birlikte incelendiğinde başka bir seçeneğin her açıdan eşit veya daha iyi olup en az birinde üstün olduğu seçenekleri ayırır. Eksik fiyatı sıfır saymaz. Küçük örneklemden kesin kazanan çıkarmaz. ([Calibra])
2. Hakem gerekçesi — İki geçişin kararlarını, olasılıklarını, ölçüt ağırlığını ve belirsizliğin puana etkisini hassas verileri ayıklayarak gösterir. ([RubricLoop])
3. Referans karşılaştırması — Aynı koşullarda önceki sonuca göre değişimi gösterir. Ortam veya görev değişmişse uyarır. ([EvalCore Rust])
4. Studio raporu — Bu üç görünümü aynı deney ekranında birleştirir.

Çıkış koşulu — Eksik maliyet, eşit sonuç, çelişen hakemler ve uyumsuz ortam örnekleri doğru gösterilir. Mevcut puanlama değişmez.

## 0.5.0 · Tekrar üretilebilirlik

1. Kayıt ve yeniden oynatma — İzinle saklanan model ve hakem yanıtlarıyla değerlendirmeyi yeni çağrı ücreti olmadan tekrarlar. ([EvalCore Rust])
2. Yerel model desteği — Ollama ve LM Studio ile yerel uç noktaları aynı deneyde sınamayı sağlar. ([Calibra])
3. Jev güvenilirliği — Bilinen örneklerde karar doğruluğunu ve olasılık kalibrasyonunu ayrı raporlar. Araştırma puanına otomatik eklemez. ([RubricLoop])

Çıkış koşulu — Kayıttan tekrar ağ kapalıyken doğrulanır. Kalibrasyon bağımsız vakalarla raporlanır.

## 1.0 · Kararlı kullanım

1. Deney matrisi — Model, beceri, araç, ortam ve tekrar sayısını birlikte planlar ve toplam iş yükünü önceden gösterir. ([Calibra])
2. Oturumdan test vakası — Özel verileri ayıklanmış örnekleri araştırmacının onayına sunar. Aynı vakaya ait tekrarları bağımsız saymaz. ([RELAI])
3. Kararlı API ve paket — Belgelenmiş kurulum, sürüm uyumluluğu ve geçiş örnekleriyle başka projelere entegrasyonu kolaylaştırır.

Çıkış koşulu — Örnek projeler desteklenen arayüzlerle kurulabilir. Veri aktarımı ve gerçek koşular kullanıcı denetiminde kalır.

[Calibra]: https://github.com/Swival/calibra
[RubricLoop]: https://pypi.org/project/rubricloop/
[EvalCore Rust]: https://github.com/Eval-core/evalcore
[RELAI]: https://github.com/relai-ai/agent-eval-loop
