# Chorkesar AI Nazoratchi

Broyler ferma uchun AI agent. U quyidagi vazifalarni bajaradi:

- **nazoratchi:** topshiriq beradi va bajarilishini so'rab turadi;
- **buxgalter:** mijozlar qarzi va to'lovlarini, xarajatlarni yuritadi;
- **kamera tahlilchisi:** do'kon mijozlarini sanaydi, ish joyidagi yo'qlikni va shubhali holatlarni aniqlaydi.

Agent Telegram guruhlarda oddiy a'zo sifatida o'tiradi.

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

## O'rnatish

### 1. Kerakli narsalar

1. **Claude API kaliti:** console.anthropic.com → API Keys.
2. **Agent uchun alohida SIM-karta.** Bu raqamda Telegram akkaunt ochiladi: ism "Nazoratchi", rasm qo'yiladi. Akkaunt barcha guruhlarga qo'shiladi.
3. **Shu akkaunt uchun API_ID va API_HASH:** my.telegram.org → API development tools.
4. **Rasmiy bot** (@BotFather → /newbot) tugmalar uchun kerak. U ham guruhlarga qo'shiladi.

### 2. Serverda ishga tushirish

```bash
cp .env.example .env              # kalitlarni yozing
cp config/org.example.yaml config/org.yaml    # bo'limlar, xodimlar, mijozlar, hisobotlar
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.login     # agent akkauntiga kirish (SMS kod), bir marta
.venv/bin/python -m app.seed config/org.yaml
.venv/bin/python -m app.main
```

Docker bilan ishga tushirish: `docker compose up -d`. Undan oldin `app.login` buyrug'ini bir marta lokalda bajaring va `data/` papkani serverga ko'chiring.

### 3. Kamera serveri (fermadagi kompyuter)

```bash
pip install -r requirements-vision.txt
cp config/cameras.example.yaml config/cameras.yaml   # IP, login, zonalarni yozing
python -m app.vision.worker
```

- Hikvision kameralarda sub-stream ishlatiladi: `/Streaming/Channels/102`.
- 8–10 ta kamera uchun NVIDIA GPU'li kompyuter (masalan, RTX 3060) yetadi. GPU bo'lmasa, `fps: 1-2` qilib qo'ying.
- Video internetga chiqmaydi. Serverga faqat hodisa va kerakli kadr yuboriladi.

## Tekshirish

```bash
.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q
```

## Huquqiy tomoni (majburiy)

Kamera va AI nazorati joriy qilinishidan oldin xodimlar **yozma ravishda** xabardor qilinishi kerak: ichki buyruq va mehnat shartnomasiga qo'shimcha. Tizim ataylab **yuzni tanimaydi**. Xodim kamera orqali "stol zonasi" bo'yicha aniqlanadi, shuning uchun biometrik ma'lumot yig'ilmaydi.
