# O'rnatish va ishga tushirish

## 1. Kerakli ma'lumotlarni oling
- **api_id / api_hash** — https://my.telegram.org ("API development tools")
- **BOT_TOKEN** — @BotFather orqali yangi bot yaratib oling
- **GEMINI_API_KEY** — https://aistudio.google.com/apikey (bepul)
- Botni o'z **Nukus jumis kanalingizga admin** qilib qo'shing (post joylash huquqi bilan)

## 2. Session string oling (faqat 1 marta, o'z kompyuteringizda)
```
pip install telethon
python session_login.py
```
Chiqqan uzun matn — `SESSION_STRING`.

## 3. Muhit o'zgaruvchilari (Railway → Variables)
```
API_ID=...
API_HASH=...
SESSION_STRING=...
BOT_TOKEN=...
ADMIN_IDS=sizning_telegram_user_id
DEST_CHANNEL=@nukus_jumis_kanal_username
GEMINI_API_KEY=...
```
`GEMINI_API_KEY` ikki vazifa uchun ishlatiladi: postni "ish e'lonimi?" deb tasniflash va rus/ingliz/o'zbekcha postlarni qoraqalpoqchaga tarjima qilish. Kalit qo'yilmasa, bot oddiy kalit-so'z filtriga o'tadi va tarjima qilmaydi.

## 4. Railway'ga joylash
- Shu papkani GitHub'ga yuklang, Railway loyihasini repo'ga ulang
- `requirements.txt` (telethon, httpx va boshqalar) va `Procfile` (worker) avtomatik aniqlanadi

## 5. Botni sinab ko'ring
`/start` yozing:
- **Kanal qo'shish** — kanaldan bitta postni botga forward qiling
- **Kanallar ro'yxati** — "O'chirish" tugmasi bilan
- **Statistika**

Manba kanalda yangi ish e'loni chiqsa va takrorlanmagan bo'lsa, qoraqalpoqchaga tarjima qilinib kanalingizga tushadi. Post allaqachon qoraqalpoqcha bo'lsa (kirill yoki lotin), o'zgartirilmaydi.

## 6. Botga erkin yozish
Tugmalardan tashqari oddiy xabar yozsangiz, Gemini javob beradi.

## Eslatma
- Forward cheklangan kanallarni manba qila olmaysiz.
- `pending_add` xotirada saqlanadi — bot qayta ishga tushsa, "Kanal qo'shish"ni qayta bosing.
- Tarjima lotin yozuvida chiqadi; o'zgartirish uchun `translator.py`dagi `OUTPUT_SCRIPT`.
