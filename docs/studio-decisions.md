# CriteriaLoop Studio | Ürün kararları ve kabul ölçütleri

**Durum — Onaylandı.** Bu belge geliştirme hedefini tanımlar. Mevcut kodda henüz tamamlanmamış davranışlar vardır. Eski taslaklarda seçenek olarak geçen konularda aşağıdaki sürüm sınırları geçerlidir. Sonraki geliştirici, kullanıcı yeni bir karar vermedikçe bu kapsamı korur.

**Ürün sürümü** Studio’nun özelliklerini, **araştırma sürümü** belirli bir deneyin sabitlenmiş kurallarını ifade eder. Ürün değişikliği geçmiş bir araştırmanın kilidini, puanını, harcama kaydını veya onayını değiştirmez.

## Sürüm sınırları

| Konu | İlk ürün sürümü | İkinci ürün sürümü | Daha sonraki sürümler |
|---|---|---|---|
| Geçmiş | Kullanıcının cihazında yerel kayıt | Yerel kullanım sürer. İsteğe bağlı Google Drive senkronizasyonu eklenir. | Başka hizmetler için karar yok. |
| Yedek | Dosya indir ve dosyadan geri yükle | Dosya işlemleri Drive olmadan da çalışır. | Merkezi yedek hizmeti planlanmadı. |
| Karar | Motor ölçer ve önerir. İnsan inceler ve karar verir. | Aynı temel akış korunur. | Değişiklik için yeni karar gerekir. |
| Yapay zekâ hakemi | Yalnızca TypeSafe Jev, isteğe bağlı ve başlangıçta kapalı | Yeni hakem taahhüdü yok. | Başka hakemler eklenebilir. Sağlayıcı ve tarih seçilmedi. |

İlk sürümde CriteriaLoop hesabı, merkezi kullanıcı veritabanı, Supabase, Google girişi veya Drive bağlantısı kurulmaz. Yerel saklama için mevcut çalışma alanı kullanılabilir. Kullanıcı geçmişi için ikinci bir veri kaynağı oluşturmak gerekmez. Web üzerinden dağıtımın zamanı ve altyapısı ayrı bir konudur.

## Kullanıcının göreceği sekiz adım

1. Araştırma konusu
2. Vakalar
3. Araştırma koşuları ve planı
4. Modeller ve hakem
5. Pilot
6. Kalibrasyon
7. Ana koşu
8. Değerlendirme, rapor ve nihai sonuç

Vaka bankası korunur. Teknik kontroller ilgili adımın içinde yapılır. İlerleme, engel, sıradaki işlem, dışarı gidecek veri ve maliyet anlaşılır biçimde gösterilir. Ücretli işlem ve veri aktarımı için onaylar korunur.

Dördüncü adım model veya hakem seçilmeden taslak olarak geçilebilir. Pilotun teknik hazırlıkları beşinci adımda, pilotun sonuçlarına dayanan araştırma kararı altıncı adımda kalır.

## Yerel kayıt ve dosya yedeği

### Kullanıcının göreceği davranış

- Yeni çalışma alanı boş geçmişle açılır. Geliştiricinin araştırmaları, yayınları, kişisel ayarları veya örnek harcamaları kullanıcı geçmişine eklenmez. Vaka bankası korunur.
- Taslak eksik olsa bile kaydedilebilir. Aynı çalışma alanı yeniden açıldığında araştırmalar, sürümler, son tamamlanan adım ve bekleyen işlem görünür. Uygulama açılışında dış servise istek gönderilmez ve yarım kalan ücretli işlem otomatik başlamaz.
- Ayarlarda iki işlem yeterlidir. **Yedeği indir** taşınabilir bir dosya oluşturur. **Yedekten geri yükle** kullanıcının seçtiği dosyayı doğrular ve içeriğini yüklemeden önce özetler. Bunlar araştırma sihirbazına yeni adım eklemez.
- Kullanıcıya verinin hangi cihazda saklandığını, yerel veriyi silerse ne kaybedeceğini ve başka cihaza taşımak için yedek gerektiğini açıkla. Aynı yerel çalışma alanını açabilen kişiler aynı geçmişi görebilir. Uygulama içi hesap yalıtımı vaat etme.

### Yedeğin sınırları

**Geliştirme varsayımı** — İlk dosya yedeği araştırmaya devam etmek ve geçmişi görüntülemek içindir. Aşağıdaki içerik ve çakışma kuralları, bu hedefi ve gizlilik kararını uygulamak için seçilmiş kabul ölçütleridir. Tam makine veya ham deney arşivi vaat edilmez.

| Dahil et | Dışarıda bırak |
|---|---|
| Araştırma ve sürüm kimlikleri, taslaklar, planlar, ilgili vaka tanımları ve sürüm ilişkileri | API anahtarları, parolalar, oturum bilgileri, erişim ve yenileme belirteçleri, çerezler, kimlik dosyaları ve `.env` |
| Ölçütler, gizli değer içermeyen ayarlar, tamamlanan adımlar, kararlar, sonuç özetleri ve raporlar | Sağlayıcı oturum dizinleri, kimlik bilgisi depoları, geçici çalışma dizinleri, ham istek ve yanıt günlükleri |
| Biçim sürümü, içerik listesi ve bütünlük kontrolü için gerekli bilgiler | Başka bir çalışma alanının dosyaları, makineye özgü mutlak yollar ve işlemi yeniden başlatabilecek canlı yetkiler |

**Uygulama kuralı** — Çalışma klasörünü olduğu gibi arşivleme. Dışa aktarılabilecek alanları açıkça tanımla. Serbest metinlerde ve raporlarda görülen sırları da denetle. Şüpheli içeriği değeri ekrana basmadan bildir ve giderilmeden pakete alma. Dosya özel araştırma içeriği taşıyabilir. Paylaşılabilir yayın paketi olarak sunma. Yedeğe dahil olmayan kanıtları indirmeden önce belirt.

**Geri yükleme kuralı** — Bozuk, desteklenmeyen veya hedef dizin dışına yazabilecek paketi mevcut kaydı değiştirmeden reddet. İçe aktarırken kod çalıştırma. Aynı kimlik ve aynı içerik ikinci kopya üretmesin. Aynı kimlikte farklı içerik varsa mevcut kaydı koru ve kullanıcıya ayrı kopya açma veya iptal etme seçeneği sun.

**Kanıt ve yetki** — Geri yüklenen geçmişte eski kararlar görülebilir. Eksik özgün kanıt varsa sonuç yalnızca geçmiş kaydı olarak gösterilir. Doğrulanmamış koşuya “doğrulandı” işareti verilmez. Yeni bir canlı işlem için geçerli kanıt, yerel erişim ve ilgili kullanıcı onayı yeniden kontrol edilir. Dosya yüklemek harcama izni vermez.

### İkinci sürümde Drive

Kullanıcı bağlantıyı kendisi açar. Senkronizasyon kişisel Google Drive alanıyla yapılır. Google izni vermeyen kullanıcı yerel özelliklerin tamamını kullanabilir. Aynı gizlilik sınırları senkronizasyonda da geçerlidir. Bağlantı kesilirse yerel kayıt korunur. İki cihazda değişmiş bir araştırmanın üzerine sessizce yazılmaz. İlk sürümde senkronizasyon altyapısı, gizli bir arka plan işi veya yeni bir hesap sistemi kurma.

## Karar yetkisi

**Teslim kararı** — Motor yerel kanıtı ve seçildiyse Jev yanıtlarını sabit kurala göre puanlar. Teslim başına insan incelemesi isteğe bağlıdır. Pilot sonunda araştırmanın devamı için ayrıca gerekçeli insan kararı gerekir.

| Sorumlu | Yapar | Yetki sınırı |
|---|---|---|
| Motor | Beklenen çıktıyı sınar, süreyi ve değişimi hesaplar, kanıtı doğrular, pilotun yeterliliğini inceler ve gerekçeli öneri üretir. | Nitel bir özelliğe kanıtsız puan veremez. Ana koşu, harcama veya yayın onayı veremez. |
| İnsan | Ölçütleri belirler, gerekli nitel incelemeyi yapar, kanıtı ve öneriyi değerlendirir. Devam, düzeltme veya durdurma kararını gerekçesiyle kaydeder. | Eksik kanıtı tamamlanmış sayamaz, zorunlu bir başarısızlığı geçer olarak işaretleyemez ve sabitlenmiş kuralları geriye dönük değiştiremez. |
| Jev | Seçilen gereksinimleri iki seçenek sırasıyla değerlendirir. | Yerel hatayı geçersiz kılamaz ve koşu başlatamaz. |

**Varsayılan kullanım** — Yerel gereksinimler 10 puanı eşit paylaşır. Jev ve teslim başına insan incelemesi ayrı ayrı açılabilir.

**Jev açıkken** — Yerel gereksinimler 8,5 puanı, Jev ölçütleri 1,5 puanı kendi içinde eşit paylaşır. Seçilmiş insan incelemesi ayrı bir başarı koşuludur. Eski planlar kayıtlı kurallarını korur.

### Modeller ve hakem birbirinden bağımsızdır

1. Araştırmacı konu, vaka, beklenen çıktı, yöntem, tekrar sayısı, değerlendirme ölçütleri ve planı bir model seçmeden, API anahtarı girmeden ve dış çağrı yapmadan oluşturup kaydedebilir. Bu aşamada model sayısı bilinmiyorsa koşu sayısı ve maliyet için “henüz hesaplanamıyor” gösterilir.
2. Bir ajan çalıştırılacaksa o ajanın modeli, erişimi ve ilgili maliyeti çalıştırılacak plan sabitlenmeden önce doğrulanır. Bu seçim hakemi açmaz. Mevcut ajan sağlayıcıları görev yürütme amacıyla kullanılmaya devam edebilir.
3. Dördüncü adımda **Jev desteği** başlangıçta kapalıdır. Anahtarın bulunması veya eski bir projede Jev kullanılması seçeneği kendiliğinden açmaz. İlk sürümde başka bir hakem seçicisi, özel model adresi veya genel hakem eklenti sistemi geliştirme.
4. Jev kapalıysa hakem sorusu, Jev anahtarı, Jev fiyatı, ücretli kontrol örneği ve Jev yanıt dosyası gerekmez. Planlanan Jev isteği ve Jev maliyeti sıfırdır. Ajan kullanımını ayrı göster. Eksik hakem raporu üretme ve sahte başarılı yanıt yazma.

### Bir ölçüt nasıl değerlendirilir?

- **Kesin davranış** — Beklenen çıktı, sınır durumu ve gerileme yerel kontrollerle ölçülür. Aynı davranış başka bir ad altında ikinci kez puanlanmaz.
- **Ölçüt** — Soru ve iki seçeneğin koşulları önceden belirlenir. Aynı gereksinimin testlerinde ortak ad kullanılır. Bu ad Jev ölçütünün kimliğiyle aynıysa ilgili testler yerel puanın payından ve paydasından çıkar. Hata kanıtı bağlı ölçütü sıfırlar. Birleşik zorunlu kontrol `-` ile yalnızca geçiş koşulu olur.
- **Kapsam dışı** — Ölçülmeyen boyut “ölçülmedi” olarak gösterilir. Otomatik olarak tam puan veya sıfır verilmez. Zorunlu bir ölçütün kanıtı eksikse “bekliyor” denir, sonuç kesinleştirilmez.
- **Puanlama** — Tüm örnekleri geçen yerel gereksinim payını alır. Teslimde iki sırada aynı etiket en az %80 ile seçilirse geçti tam, kaldı sıfır puandır. Diğer geçerli çiftlerde iki geçti olasılığının ortalaması ölçüt ağırlığıyla çarpılır. Zorunlu kontroller ve yuvarlama öncesi en az 7/10 gerekir. Zorunlu ihlalde tavan 5 puandır. Ham ve son puan birlikte gösterilir.

## Pilot kapsamı ve tekrarlar

**Onaylanan ürün kararı.** Bu bölüm yeni planların hedef davranışını tanımlar. Mevcut sabit planların matrisleri, tekrar sayıları, kanıtları ve onayları korunur.

Pilot, ana koşudan önce görevlerin, ajanların, yöntemlerin, puanlamanın ve kanıt kaydının çalıştığını kontrol eder. Kapsam ve tahmini hacim, plan sabitlenmeden önce gösterilir. Varsayılan pilot tekrarı birdir. Ana tekrar sayısı ayrı seçilir.

| Kapsam | Bir pilot tekrarında çalışacak kombinasyonlar |
|---|---|
| Standart (varsayılan) | Her vaka ve model profili için bir yöntem çalışır. Yöntemler önceden ve dengeli dağıtılır. Hangi kombinasyonların atlandığı gösterilir. |
| Tam kapsamlı | Her vaka, model profili ve yöntem kombinasyonu bir kez çalışır. |

- Ana koşu bütün planlı kombinasyonları kendi tekrar sayısıyla çalıştırır. Pilot gözlemleri ana sonuca katılmaz.
- Yeni planlarda her kombinasyon için dört geçerli pilot tekrarı zorunluluğu kaldırılır. Kontroller, seçilen pilot kapsamına göre beklenen kayıtları doğrular. Planda bulunmayan bir kombinasyon ile planlanıp eksik kalan bir koşu ayrı gösterilir.
- Tek gözlemle tekrar tutarlılığı ölçülemez. Aynı vaka ve profilde karşılaştırılmayan yöntemler için fark hesaplanmaz. Yetersiz kapsam, doğrulanmış başarı sayılmaz. Güç tahmini ve nihai çıkarımın kendi yeterlilik koşulları korunur.
- Ek pilot yalnız gerekçesi, kapsamı ve tüketimi gösterilerek ayrı kullanıcı onayıyla yapılır. Otomatik tekrar yoktur.
- Jev'in bilinen örneklerle sınanması ajan pilotundan ayrıdır. Pilot sonrası araştırma kalibrasyonu ve gerekçeli insan kararı her iki kapsamda da zorunludur. Ana koşu ayrı onay gerektirir.

Uygulama kontrolünde iki vaka, iki profil, iki yöntem ve dört ana tekrar için standart pilotta 4, tam kapsamlı pilotta 8 ve her iki durumda ana aşamada 32 koşu beklenir. Bu değişiklik sihirbaza yeni adım eklemez.

### İşlevsel pilotu ayrı ölçme

Dördüncü adımda yeni SDD planları için isteğe bağlı bir seçimdir. Eski planlar önceki sırayı korur. Kullanıcı seçerse motor davranışları yerel gereksinimlerle ölçer. Jev’in 1,5 puanı için çalıştırılabilir kontrollerden ayrı kod kalitesi soruları gerekir. Aynı kimliği iki kaynakta kullanmak engellenir. Farklı adlarla aynı davranışın sorulmamasını araştırmacı kontrol eder.

Beşinci adımda doğrulanmış pilot kayıtlarından ilk teslim, yeni talep, gerileme, zaman ve 8,5 üzerinden yerel puan gösterilir. Henüz yapılmamış veya tamamlanıp başarısız olmuş Jev kalibrasyonu bu ölçümü engellemez. Eksik veya bozuk kanıtta işlem durur. Jev kontrolü geçene kadar kalite puanı, toplam puan ve ana aşama kapalıdır. Altıncı adımdaki araştırma kararı ve her ücretli işlemin ayrı onayı korunur.

## Kalibrasyon ve durma kuralları

| Kontrol | Ne zaman uygulanır? | Başarısız olursa |
|---|---|---|
| Yerel doğrulama | Otomatik ölçüt varsa pilot öncesinde. Doğru örneklerin geçtiğini, kusurlu örneklerin amaçlanan kontrolde kaldığını doğrula. | Hatalı örneği, testi veya ölçütü göster. Çökme beklenen yanlış çıktı sayılmaz. |
| İnsan incelemesi | Nitel ölçüt varsa örneklerle karar koşullarını açıkla. Pilot sonunda insan araştırma kararını verir. | Zorunlu değerlendirme eksikse tamamlanana kadar karar bekler. |
| Jev hakem kalibrasyonu | Jev seçilmişse pilot adımında ayrı ücretli işlem onayıyla. Ayrı işlevsel pilot seçilmişse yerel ölçümden sonra. | Geçmeyen ölçütü, yanlış kararı, düşük güveni veya teknik hatayı ayrı göster. Otomatik tekrar yapma. |
| Araştırma kalibrasyonu | Her pilotun sonunda, Jev kapalıyken de. | Motor örneklem, kapsam, ayırt edicilik, taban ve tavan etkileri, tekrar tutarlılığı ve teknik hataları raporlar. İnsan izin verilen kararı gerekçesiyle kaydeder. |

**Jev seçilmişse** bilinen örneklerde iki geçiş yapılır. İkinci geçişte seçenek sırası ters çevrilir. Her ölçütte her iki geçiş de beklenen etiketi seçmeli ve seçilen etiketin olasılığı her seferinde en az %80 olmalıdır. Tam %80 kabul edilir. Ortalama almak, tek geçişi yeterli saymak veya eşiği düşürmek yasaktır. Hizmetin ayrı `confidence` alanı bu ölçütün yerine geçmez.

**Örnek kararlar**

- İki doğru kararın olasılıkları %82 ve %79 ise Jev kontrolü geçmez. İkinci turdaki eksik güven açıkça gösterilir.
- Jev seçilmemişse hakem kontrolü “uygulanmıyor” olarak görünür. Kullanıcı pilot sonucunu yine inceler. Araştırma kalibrasyonu ve insan onayı korunur.
- Jev seçilmiş ve kontrolü başarısız olmuşsa aynı sabit planda Jev kendiliğinden kapatılamaz. Yöntem değişecekse eski kayıtlar korunur ve yeni taslak hazırlanır. Teknik hata ile değerlendirme hatasını aynı başlıkta toplama.
- Zorunlu kanıt eksikse ana koşu açılamaz. Yalnızca protokolün izin verdiği uyarılar için insan gerekçeli istisna kaydedebilir. Motorun olumlu önerisi ayrı bir çalıştırma onayının yerine geçmez.

**Veri aktarımı** — Jev açıldığında gönderilecek görev metnini, ilgili değişiklik isteğini, kimlikten arındırılmış aday çıktısını veya kontrol örneğini, soruları ve değerlendirme kurallarını özetle. Planlanan istek sayısını ve maliyet bilgisini göster. Beklenen etiketleri, gizli eşleştirmeleri, kullanıcı kimliğini, oturum bilgilerini ve gereksiz dosyaları değerlendirme içeriğine ekleme. Seçeneği açmak çağrı izni vermez. Eski sonuçları açmak yeni ücretli istek üretmez.

## Geliştirici için kabul kontrolü

Aşağıdaki denemeler ürün doğrulamasıdır. Kullanıcıya yeni adım olarak gösterilmez.

| Deneme | Kabul edilen sonuç |
|---|---|
| Temiz kurulum, ağ kapalı, anahtar yok | Boş geçmiş açılır. Vaka ve plan oluşturulur, kaydedilir, kapanıp yeniden açıldığında aynı adımdan devam edilir. |
| Dosya yedeği ve başka bir boş çalışma alanına geri yükleme | Planlar, ilgili vakalar, sürümler, kararlar ve sonuç özetleri korunur. Sır içeren deneme değerleri yedeğe girmez. |
| Aynı yedeği iki kez yükleme, kimlik çakışması ve bozuk dosya | Kopyalar çoğalmaz. Değişmiş kayıt kaybolmaz. Geçersiz yükleme mevcut alanı bozmaz. |
| Jev kapalı, yerel deneme verisi ve insan kararı | Studio ve komut satırı aynı sonucu verir. Hakem isteği, ağ çağrısı ve Jev harcaması sıfırdır. Araştırma kalibrasyonu tamamlanır. |
| Jev açık, kayıtlı sentetik yanıtlar | %80 sınırı, yanlış etiket, çelişkili geçişler, eksik yanıt ve teknik hata ayrı sınanır. Canlı ücretli çağrı gerekmez. |
| Başarısız bir kontrolü açıp yeniden inceleme | Engel ve kanıt görünür. Yeni istek, otomatik tekrar, onay veya ana koşu oluşmaz. |
| Eski çalışma ve yeni değerlendirme yöntemi | Eski sonuç ve kilit değişmez. Yeni plan kendi ölçütleri ve kendi onaylarıyla başlar. |

### Mevcut uygulamadan geçiş

Önce planın taslak olarak kaydedilebildiğini, ardından çalıştırma anındaki şartları sınayın. Aynı kurallar Studio ve komut satırında geçerli olmalı. Yalnızca arayüzde bir düğmeyi gizlemek yeterli değildir.

- `research.py` ve `casebank.py` içinde model profili, hakem ölçütü ve çağrı hesabı zorunluluklarını denetleyin.
- `studio.py`, `approval.py` ve `runner.py` içinde sıradaki işlemi, gerekli kanıtları ve insan onayını seçilen yönteme bağlayın.
- `judge.py`, `scoring.py` ve `spending.py` içinde hakem görüşü, puan, güven eşiği ve masrafların ayrı kaldığını doğrulayın.
- Mevcut yerel çalışma alanını ve vaka bankasını kullanın. İkinci sürüm özelliklerini önden geliştirmeyin. Kişisel araştırma ayrıntılarını ürün belgelerine koymayın.
