# X Sentiment Mapper

Bu proje, **X (Twitter) API v2** ve **Google Gemini API** kullanarak iki temel görevi gerçekleştiren modüler bir veri toplama ve analiz uygulamasıdır:

1. **Sosyal Grafik Haritalama (Network Mapper):** Hedef bir X hesabının takipçi ve takip edilen listelerini çekerek aralarındaki karşılıklı (mutual) ilişkileri haritalandırır.
2. **Duygu Analizi Hattı (Sentiment Pipeline):** Belirli bir anahtar kelimeye göre son 7 güne ait Türkçe tweetleri çeker, Google Gemini API (`gemini-2.5-flash`) ile yapılandırılmış duygu analizine tabi tutar ve sonuçları günlük bazda depolar.

---

## 🚀 Öne Çıkan Özellikler

- **Yapılandırılmış LLM Çıktısı (Structured Outputs):** Google GenAI SDK'nın `response_schema` özelliği sayesinde Gemini'nin rastgele metin üretmesi engellenir. Çıktılar doğrudan Pydantic veri modeline (`SentimentResult`) uygun şekilde doğrulanmış JSON olarak alınır.
- **Katı Bütçe Kontrolü (Daily Budget Manager):** X API v2'nin tweet okuma maliyeti ($0.005 / tweet) göz önünde bulundurularak günlük harcama sınırı (`DAILY_TWEET_READ_BUDGET`) yerel bir JSON durum dosyasında (`.budget_state.json`) takip edilir. Bütçe bittiğinde pipeline otomatik olarak durur ve maliyet aşımını engeller.
- **Gelişmiş Hata Toleransı (Exponential Backoff):** X API'nin istek limitleri (Rate Limits) için akıllı üssel bekleme dekoratörü uygulanmıştır. API'den dönen HTTP 429 (`Retry-After` veya `x-rate-limit-reset`) başlıklarını otomatik olarak algılayıp tam olarak gereken süre boyunca bekler.
- **Günlük Zamanlayıcı (Scheduler):** `APScheduler` ile zamanlanmış arka plan görevi olarak çalıştırılabilir. Ayarlanan UTC saatinde günlük aramayı ve duygu analizini otomatik başlatır.

---

## 🛠️ Kurulum ve Gereksinimler

Proje **Python 3.12+** sürümü ile uyumludur.

### 1. Bağımlılıkların Yüklenmesi

Terminalden proje dizinine giderek gerekli kütüphaneleri yükleyin:

```bash
# Bağımlılıkları yükleyin
pip install -r requirements.txt
```

_(Not: Dilerseniz kurulumdan önce bir sanal ortam (`python3 -m venv .venv` ve `source .venv/activate`) oluşturarak kütüphaneleri izole edebilirsiniz.)_

### 2. Yapılandırma (`.env` Dosyası)

Kök dizindeki `.env.example` dosyasını kopyalayarak `.env` adında yeni bir dosya oluşturun:

```bash
cp .env.example .env
```

`.env` dosyasını açıp aşağıdaki alanları kendi API anahtarlarınızla doldurun:

```ini
# --- X (Twitter) Geliştirici Bilgileri ---
X_BEARER_TOKEN=your_bearer_token_here
X_API_KEY=your_api_key_here
X_API_SECRET=your_api_secret_here
X_ACCESS_TOKEN=your_access_token_here
X_ACCESS_TOKEN_SECRET=your_access_token_secret_here

# --- Google Gemini API Bilgileri ---
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash

# --- Bütçe ve Arama Kontrolleri ---
DAILY_TWEET_READ_BUDGET=200       # Günlük okunacak maksimum tweet sayısı
TWEETS_PER_SEARCH_PAGE=10         # İstek başına çekilecek tweet adedi (Min: 10, Max: 100)
SEARCH_KEYWORD=Ankara             # Aranacak anahtar kelime
SEARCH_LANG_FILTER=tr             # Dil filtresi (Kapatmak için boş bırakın)

# --- Scheduler Ayarları (UTC Saat Dilimi) ---
SCHEDULE_HOUR=8                   # Her gün saat 08:00'de çalışır
SCHEDULE_MINUTE=0

# --- Depolama ---
RESULTS_DIR=results               # Çıktıların kaydedileceği klasör
```

---

## 💻 Kullanım Kılavuzu

Uygulama `main.py` dosyası üzerinden CLI (komut satırı) komutları ile yönetilir:

### 1. Sosyal Grafik Haritalama (`map`)

Belirtilen bir kullanıcının takipçilerini ve takip ettiği kişileri çekerek kaydeder:

```bash
.venv/bin/python main.py map --handle KULLANICI_ADI --max-followers 500 --max-following 500

```

- **Parametreler:**
  - `--handle`: Hedef X kullanıcı adı (başında @ olmadan).
  - `--max-followers`: Çekilecek maksimum takipçi sayısı (varsayılan: 1000).
  - `--max-following`: Çekilecek maksimum takip edilen sayısı (varsayılan: 1000).
  - `--no-save`: Sonucu diske kaydetmeden sadece terminalde özet gösterir.

### 2. Duygu Analizini Hemen Çalıştırma (`pipeline`)

Scheduler'ı beklemeden duygu analizi döngüsünü hemen tek seferlik çalıştırır:

```bash
python main.py pipeline
```

### 3. Günlük Zamanlayıcıyı Başlatma (`schedule`)

Uygulamayı sürekli çalışır halde bırakarak her gün belirlenen saatte (`SCHEDULE_HOUR:SCHEDULE_MINUTE`) duygu analizi yapmasını sağlar:

```bash
python main.py schedule
```

### 4. Bütçe Durumunu Sorgulama (`budget`)

Bugün X API üzerinden kaç tweet okunduğunu, kalan bütçeyi ve tahmini dolar maliyetini gösterir:

```bash
python main.py budget
```

### 5. RabbitMQ ve Excel ile Gelişmiş Duygu Analizi (`search` & `consume`)

Bu akışta X'ten tweet çekme işlemi ile Gemini duygu analizi ve Excel raporlama işlemleri birbirinden ayrılmıştır (Producer-Consumer Yapısı). Ayrıca çekilen tweetler yerel olarak önbelleğe alınarak X API kullanımları minimize edilir.

#### Adım 1: RabbitMQ Servisini Başlatma

RabbitMQ çalışır durumda olmalıdır. Docker kullanarak hızlıca başlatabilirsiniz:

```bash
docker run -d --name rabbitmq -p 5672:5672 -p 15672:15672 rabbitmq:3-management
```

#### Adım 2: Tweet Arama ve Sıraya Alma (`search`)

X API'den belirlediğiniz kelimeye göre son tweetleri çeker ve RabbitMQ kuyruğuna (`x_sentiment_queue`) yazar:

```bash
python main.py search --word Ankara --limit 100 --lang tr
```

- **Parametreler:**
  - `--word`, `-w`: Aranacak anahtar kelime (zorunlu).
  - `--limit`, `-l`: Çekilecek maksimum tweet sayısı (varsayılan: 100).
  - `--lang`, `-g`: Arama dil filtresi (varsayılan: tr).
  - `--no-budget`: Günlük tweet okuma bütçesi kontrolünü atlar.
  - `--use-cache`, `-c`: X API'ye gitmek yerine en son başarılı aramanın yerel önbellek dosyasını (`results/search_cache.json`) kullanır. X API kullanım sınırınızı ve bütçenizi tüketmez.

#### Adım 3: Kuyruğu Tüketme, Gemini Analizi ve Excel Raporlama (`consume`)

Kuyruktaki tweetleri sırayla çeker, Gemini ile analiz eder ve her adımdan sonra Excel dosyasını güncelleyerek kaydeder:

```bash
python main.py consume --output results/ankara_analizi.xlsx
```

- **Parametreler:**
  - `--output`, `-o`: Kaydedilecek Excel dosyasının yolu (varsayılan: `results/search_results.xlsx`).

---

## 📂 Çıktı Formatları ve Depolama

Tüm çıktılar `.env` dosyasında belirtilen `results/` dizinine kaydedilir:

### A. Duygu Analizi Çıktıları (`results/sentiment_YYYY-MM-DD.ndjson`)

Duygu analizleri günlük rotasyonla **NDJSON** (Newline Delimited JSON) formatında kaydedilir. Her satır bağımsız bir JSON objesidir:

```json
{
  "tweet_id": "1804918239081239012",
  "sentiment": "Pozitif",
  "sentiment_score": 0.85,
  "key_topic": "Ulaşım",
  "summary_reason": "Ankara metrosundaki yeni sefer saatlerinin artırılması kararı vatandaşlar tarafından memnuniyetle karşılanmış."
}
```

### B. Sosyal Grafik Çıktıları (`results/network_<handle>_YYYYMMDD_HHMMSS.json`)

Haritalanan kullanıcıların takipçi ve takip edilen bilgileri detaylı olarak JSON dosyasına kaydedilir:

```json
{
  "target_handle": "kullanici_adi",
  "fetched_at": "2026-06-23T08:15:30.123456",
  "followers": [
    {
      "user_id": "123456",
      "username": "takipci_1",
      "name": "Takipçi Bir",
      "description": "Profil açıklaması...",
      "followers_count": 150,
      "following_count": 200
    }
  ],
  "following": [...]
}
```

---

## 📝 Künye

* **Geliştirici:** Ucanble Teknoloji
* **Teknoloji Yığını:**
  * **Dil:** Python 3.12+
  * **X (Twitter) Entegrasyonu:** Tweepy (v4)
  * **Yapay Zeka (LLM):** Google GenAI SDK (`gemini-2.5-flash`)
  * **Kuyruk Yönetimi:** RabbitMQ (`pika`)
  * **Raporlama:** Openpyxl (Excel Entegrasyonu)
  * **Zamanlayıcı:** APScheduler (Advanced Python Scheduler)
* **AI Asistanı:** Antigravity (Google DeepMind)
