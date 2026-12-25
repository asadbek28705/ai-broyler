# Chorkesar AI Nazoratchi

Broyler ferma uchun AI agent. U quyidagi vazifalarni bajaradi:

- **nazoratchi:** topshiriq beradi va bajarilishini so'rab turadi;
- **buxgalter:** mijozlar qarzi va to'lovlarini, xarajatlarni yuritadi;
- **kamera tahlilchisi:** do'kon mijozlarini sanaydi, ish joyidagi yo'qlikni va shubhali holatlarni aniqlaydi.

Agent Telegram guruhlarda oddiy a'zo sifatida o'tiradi.

## AI agentlar jamoasi

Agentlarning barchasi bitta Telegram akkauntdan ishlaydi. Har bir xabar boshida uni qaysi agent yozgani ko'rsatiladi, masalan "🧮 Buxgalter". Agentlar bir-biriga ish topshira oladi (`delegate`).

| Agent | Vazifasi |
|---|---|
| 🧭 Nazoratchi | Topshiriqlar, yig'ilishlar, hisobot muddatlari, uzrlar, javob bermaganlarni qayta so'rash |
| 🧮 Buxgalter | Qarzlar, cheklarni o'qish, to'lovlar, xarajatlar |
| 📹 Kuzatuvchi | Kameralar: ish joyida yo'qlik, kech qolish, shubhali harakat |
| 📦 Omborchi | Ombor qoldig'i, buyurtmalar, tarozi (rasm va tonna, netto), jo'natmalar |
| 📊 Tahlilchi | Statistika, kunlik va haftalik Excel hisobotlar |

## Sahifalar

| Manzil | Nima ko'rsatadi |
|---|---|
| `/` | Panel: ko'rsatkichlar, qarzlar, topshiriqlar, ombor, buyurtmalar, Excel yuklab olish va import |
| `/office` | **Virtual ofis.** Agentlar izometrik ofisda ish holatiga qarab xonalar bo'ylab yuradi, tepasida nima qilayotgani chiqadi, yonida agentlar muloqoti lentasi. "▶ Demo" tugmasi bilan namoyish qilsa bo'ladi. |
| `/kameralar` | Jonli kadrlar: xodim joyida bo'lsa **ISHLAYAPTI** (yashil), bo'lmasa **XODIM JOYIDA YO'Q · 12 DAQIQA** (qizil). Ostida har bir xodimning kun bo'yi qatnovi: kelgan vaqti, kechikishi, joyida necha foiz bo'lgani, izohsiz chiqishlari. |
| `/tarozi` | Tarozi kamerasi (jonli), bugun chiqqan netto tonna, ikkinchi tortishni kutayotgan mashinalar, rasmli tortishlar tarixi |

## Tarozi qanday avtomatlashgan

1. Mashina tarozida to'xtaydi. Indikator ko'rsatkichi 3 soniya o'zgarmay tursa, kamera serveri kameradan rasm oladi.
2. Rasm pastiga **tarozi nomi, tonna va vaqt muhrlanadi**.
3. Rasm serverga yuboriladi:
   - **1-tortish** (bo'sh mashina, tara) ochiladi.
   - Mashina yuklanib qayta tortilganda **netto = 2-tortish − 1-tortish** hisoblanadi.
4. Netto ombordan chiqim sifatida yoziladi.
5. Shu mashinaga biriktirilgan buyurtma bo'lsa:
   - buyurtma "jo'natildi" deb belgilanadi;
   - mijozga qarz qo'shiladi;
   - mijoz guruhiga rasm bilan "12.450 t jo'natildi, umumiy qarz ..." xabari ketadi.
6. Har tortish rasm bilan "Tarozi" guruhiga (chat turi `scale`) yoki rahbariyat guruhiga yuboriladi.
7. Mashina raqami kiritilmagan bo'lsa, AI raqamni rasmdan o'qiydi.

Qo'lda ham kiritsa bo'ladi: xodim tarozi ekranining rasmini Telegramga tashlasa, Omborchi raqamni o'qib yozadi.

**Tarozini ulash.** Tarozi indikatorining RS-232 chiqishi kompyuterga USB-adapter orqali (`serial://`) yoki RS-232→Ethernet konvertor orqali (`tcp://`) ulanadi. Sozlamalar ikki faylda:
- ulanish: [config/cameras.example.yaml](config/cameras.example.yaml) → `scales`;
- ish rejimi: [config/policy.yaml](config/policy.yaml) → `scales`.

## Excel

- **Panel → ⬇ Excel** tugmasi to'liq hisobotni yuklab beradi. Unda 11 ta varaq bor: umumiy ko'rsatkichlar, qarzdorlar, hisob-kitob, buyurtmalar, ombor, go'sht harakati, do'kon savdosi, xarajatlar, topshiriqlar, ish joyida bo'lish va kamera hodisalari.
- Har kuni 20:00 da Excel hisobot rahbariyatga avtomatik yuboriladi. Haftalik hisobot dushanba kuni yuboriladi.
- **Import:** mijozlar ro'yxati (ustunlar: Mijoz, Telefon, Qarz, Limit) va xodimlar ro'yxati (`POST /api/import/employees`).
- Excel faylni Telegramda agentga tashlasangiz, agent uni o'qiydi va savolingizga javob beradi.

## Nima qila oladi

| Soha | Imkoniyat |
|---|---|
| **Topshiriqlar** | Topshiriq beradi va belgilangan oraliqda "nima bo'ldi?" deb so'raydi. Muddat o'tsa tezroq so'raydi, oxirida bo'lim boshlig'iga xabar beradi. |
| **Javob nazorati** | Xabar o'qilganini ko'radi. O'qib javob bermasa "nega javob bermayapsiz?" deb yozadi. 3 marta javobsiz qolsa, bo'lim boshlig'iga yetkazadi. |
| **Uzrlar** | Kasallik, oilaviy favqulodda holat va shu kabi sabablarda ruxsat beradi. "Ishim chiqib qoldi" kabi sabablarni qabul qilmaydi va kelishni talab qiladi. Qoidalar [config/policy.yaml](config/policy.yaml) faylida. |
| **Eskalatsiya** | Muammo bo'lsa bo'lim boshlig'idan "Nima qilay?" deb so'raydi (tugmalar bilan). Rahbar qaroriga ko'ra ish tutadi: yig'ilish chaqiradi, xodimga yetkazadi. Rahbar 3 soat javob bermasa, direktorga yozadi. |
| **Yig'ilishlar** | Taklif yuboradi va tasdiq so'raydi ("Kelaman / Kela olmayman"). 60 va 15 daqiqa oldin eslatadi. Kelmaganlardan sababini so'raydi. |
| **Hisobotlar** | Kim qaysi hisobotni qachongacha tashlashini biladi. Muddatdan oldin eslatadi, muddat o'tsa talab qiladi, keyin rahbarga xabar beradi. |
| **Qarzlar** | Mijoz chek rasmini tashlasa, AI chekni o'qiydi. Masalan, 10 mln qarzga 2 mln to'lov kelsa, mijoz guruhiga "8 000 000 so'm qarz qoldi" deb yozadi. Har dushanba qarz eslatmasi yuboradi. |
| **Ishlab chiqarish** | Hosil bo'lgan, chiqib ketgan va brak go'shtni tonnada hisoblaydi. Ma'lumot tarozidan (`POST /api/scale`) yoki Telegramdan keladi. |
| **Do'kon** | Kamera kirgan mijozlarni sanaydi. Savdo bilan solishtirib konversiyani hisoblaydi. |
| **Kamera: yo'qlik** | Xodim stoli bo'sh qolsa: "25 daqiqadan beri joyingizda emassiz, qayerdasiz?" deb so'raydi. Xodim oldindan "bankka ketdim" desa, so'ramaydi. |
| **Kamera: shubhali holat** | Ish vaqtidan tashqari kirish, taqiqlangan zonada odam, uzoq turib qolish, nakladnoysiz chiqqan mashina. Bunday holatda kadr rahbariyat guruhiga yuboriladi. |
| **Kunlik hisobot** | Har kuni soat 20:00 da direktorga go'sht (t), savdo, to'lovlar, qarzlar, xarajatlar va hodisalar haqida hisobot yuboradi. |
| **Panel** | `http://server:8080/` manzilida barcha ko'rsatkichlar, eskalatsiyalar, kamera ogohlantirishlari va agent harakatlari jurnali. |

## Tuzilishi

```
Telegram (userbot + bot) ──► router ──► AI agent (Claude + 30 asbob) ──► baza (PostgreSQL)
                                              ▲                          │
Kamera serveri (fermada, YOLO) ──► /api/vision/event                    ▼
Tarozi ──► /api/scale                     scheduler (har daqiqa nazorat, kunlik hisobot)
```

- [app/brain/](app/brain/): AI agent, tizim ko'rsatmasi va asboblar.
- [app/services/followup.py](app/services/followup.py): eslatish va qayta so'rash dvigateli.
- [app/services/escalation.py](app/services/escalation.py): rahbarga yetkazish.
- [app/services/accounting.py](app/services/accounting.py): buxgalteriya va statistika.
- [app/vision/worker.py](app/vision/worker.py): kamera tahlili.

**Muhim tamoyil:** uzrni qabul qilish yoki rad etish qarorini AI emas, kod qoidasi chiqaradi. AI faqat uzr toifasini aniqlaydi. Agent hech qachon o'zi "haydayman" yoki "jarima" demaydi. U faqat rahbarning qarorini, rahbar nomidan yetkazadi.

## Sozlash sahifasi (`/sozlash`)

Telegram va Claude'ni ulash uchun terminal kerak emas. Hammasi panelning o'zidan qilinadi:

1. Claude kalitini kiritasiz. "Sinab ko'rish" tugmasi agentdan haqiqiy javob olib ko'rsatadi.
2. Bot tokenini kiritasiz va bot shu zahoti ulanadi.
3. Agent akkauntiga kirasiz: api_id, api_hash va telefon raqam kiritiladi, so'ng Telegramdan kelgan kod (va 2 bosqichli parol bo'lsa, u ham).
4. Agent a'zo bo'lgan guruhlar ro'yxatdan ko'rinadi. Har biriga vazifa belgilanadi: rahbariyat, tarozi, bo'lim, mijoz yoki hisobotlar.
5. Xodimlarni qo'shasiz. Agentga yozgan noma'lum foydalanuvchini bir bosishda kerakli xodimga bog'laysiz.
6. Sinov xabarini yuborib, ulanish ishlayotganini tekshirasiz.

Kalitlar `.env` faylga yoziladi (fayl faqat egasi o'qiy oladigan qilib saqlanadi). Serverni qayta ishga tushirish shart emas.

## Tarozi (arava bilan tortish)

Tovuqlar o'z aravasida tortiladi:
- **sof kg = brutto − bo'sh arava og'irligi**;
- bo'sh arava og'irligi [config/policy.yaml](config/policy.yaml) faylida `tare_kg` sifatida belgilanadi;
- har bir arava tartib raqami bilan yoziladi;
- rasm pastiga `BRUTTO ... ARAVA ... SOF ...` muhrlanadi;
- Telegramga "N-arava, sof X kg, bugun jami Y kg" xabari yuboriladi.

**Sinov (indikatorsiz):** `CAMERAS_CONFIG=config/cameras.local.yaml python -m app.vision.worker`. Bunda noutbuk kamerasi ishlaydi va tarozi taqlid qilinadi. Bu buyruqni `scripts/kamera.command` fayli ishga tushiradi.

## Loyiha tuzilishi

```
backend/            Python (FastAPI) - API, AI agentlar, Telegram, tarozi, kamera hodisalari
  app/auth/         login, rollar (boss, admin, accountant, viewer), sessiyalar
  app/brain/        agentlar: Claude sikli, rollar, asboblar
  alembic/          baza migratsiyalari (PostgreSQL)
  tests/            pytest
frontend/           React + TypeScript (Vite) - boshliq dasturi, o'zbek/rus
config/             qoidalar (policy.yaml), kameralar, tashkilot
deploy/             Caddy (HTTPS), zaxira nusxa skripti
docker-compose.yml  server: PostgreSQL + dastur + HTTPS + kunlik zaxira
```

## Serverda ishga tushirish (Docker)

```bash
cp .env.example .env          # DOMAIN, POSTGRES_PASSWORD, API_TOKEN, ANTHROPIC_API_KEY ...
docker compose up -d --build  # baza, dastur, HTTPS (Let's Encrypt), zaxira
docker compose exec app python -m app.cli create-user boshliq --role boss --name "Ism Familiya"
```

Baza tuzilmasi har ishga tushishda avtomatik yangilanadi (Alembic). Zaxira nusxalar `backups/` papkasida, 30 kun saqlanadi.

## Lokal ishlab chiqish

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd backend
python -m app.devdb                       # lokal PostgreSQL (Docker'siz), DATABASE_URL ni .env ga yozing
python -m app.cli create-user boshliq --role boss --name "Ism"
python -m app.main                        # API: http://localhost:8080
cd ../frontend && npm install && npm run dev   # dastur: http://localhost:5173
```

## Tekshirish

```bash
cd backend && ../.venv/bin/python -m pytest -q                  # SQLite
TEST_DATABASE_URL=postgresql+asyncpg://... ../.venv/bin/python -m pytest -q   # PostgreSQL
cd ../frontend && npm run build                                    # TypeScript tekshiruvi + yig'ish
```

## Huquqiy tomoni (majburiy)

Kamera va AI nazorati joriy qilinishidan oldin xodimlar **yozma ravishda** xabardor qilinishi kerak: ichki buyruq va mehnat shartnomasiga qo'shimcha. Tizim ataylab **yuzni tanimaydi**. Xodim kamera orqali "stol zonasi" bo'yicha aniqlanadi, shuning uchun biometrik ma'lumot yig'ilmaydi.
