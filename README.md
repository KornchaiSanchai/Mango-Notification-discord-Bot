# CMU Mango Canvas → Discord Bot

บอท Discord ที่ดึง **การแจ้งเตือน (Activity Stream)** และ **งานที่ใกล้ถึงกำหนดส่ง** จาก CMU Mango Canvas แล้วโพสต์เป็น Embed ลงช่องที่กำหนด

## ความสามารถ
- ดึงการแจ้งเตือนใหม่ทุก `POLL_INTERVAL_MINUTES` นาที (ค่าเริ่มต้น 5) ส่งตามลำดับเก่า → ใหม่ แยกสีตามประเภท
- รันครั้งแรกจะ **บันทึกรายการเดิมไว้โดยไม่ส่ง** เพื่อไม่ให้สแปม
- ตรวจ To-Do ทุก 30 นาที แจ้งเตือนเมื่อเหลือเวลา **≤ 24 ชม.** และ **≤ 3 ชม.** (ส่งครั้งเดียวต่อเกณฑ์)
- Slash commands: `/due`, `/recent`, `/checknow` (ตอบกลับแบบเห็นคนเดียว)
- เวลาแสดงเป็นเวลาไทย `dd/mm/yyyy HH:MM น.` (UTC+7)

## โครงสร้าง
```
src/
  config.py          โหลด/ตรวจสอบค่า .env
  canvas_client.py   Canvas API client (timeout, 401, 429 backoff)
  storage.py         บันทึกสถานะลง data/state.json (atomic, เก็บล่าสุด 500 รายการ)
  formatter.py       แปลง HTML → ข้อความ, เวลาไทย, สร้าง Embed
  bot.py             ตัวบอท + loop + slash commands
scripts/test_canvas_api.py   ทดสอบ token และหา base URL ที่ใช้งานได้
tests/                       unit tests (pytest)
```

## เตรียม Token
1. **Canvas token:** Mango Canvas → Account → Settings → *Approved Integrations* → **+ New Access Token**
2. **Discord bot:** https://discord.com/developers/applications → New Application → *Bot* → Reset Token
   - เชิญบอทด้วย OAuth2 URL Generator: scopes `bot` + `applications.commands`
   - สิทธิ์: View Channel, Send Messages, Embed Links
3. เปิด Developer Mode ใน Discord แล้วคลิกขวาเพื่อ *Copy Server ID* / *Copy Channel ID*

## ตั้งค่า
```powershell
Copy-Item .env.example .env   # WSL/Linux: cp .env.example .env
```
แก้ไข `.env` ใส่ `DISCORD_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_CHANNEL_ID`, `CANVAS_TOKEN`

## รันบนเครื่อง
**Windows PowerShell**
```powershell
py -m venv .venv                      # หรือ python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe scripts\test_canvas_api.py   # ตรวจการเชื่อมต่อ Canvas
.\.venv\Scripts\python.exe -m src.bot                   # เริ่มบอท
```
**WSL / Linux**
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/test_canvas_api.py
python -m src.bot
```

## Docker
```bash
mkdir -p data          # Linux: sudo chown 1000:1000 data  (container รันเป็น uid 1000)
docker compose up -d --build
docker compose logs -f
```
สถานะถูกเก็บใน `./data/state.json` จึงไม่หายเมื่อ restart container

## ทดสอบ
```powershell
.\.venv\Scripts\python.exe -m pytest
```

## คำสั่ง
| คำสั่ง | คำอธิบาย |
|---|---|
| `/due` | งานที่ใกล้ถึงกำหนดส่ง 10 รายการ พร้อมเวลาที่เหลือและลิงก์ |
| `/recent` | การแจ้งเตือนล่าสุด 5 รายการ |
| `/checknow` | ตรวจการแจ้งเตือนใหม่ทันทีและรายงานจำนวนที่ส่ง |

> **ความเป็นส่วนตัว:** บอทใช้ token ของคุณ ข้อมูลที่แสดงคือข้อมูลบัญชี Mango ของคุณ ควรใช้ในเซิร์ฟเวอร์/ช่องส่วนตัว และห้าม commit ไฟล์ `.env`
>
> หากไม่ใส่ `DISCORD_GUILD_ID` คำสั่งจะ sync แบบ global ซึ่งอาจใช้เวลาถึง 1 ชั่วโมงกว่าจะแสดง
>
> ต้องการให้บอทแจ้งเตือนรายการเก่าใหม่ทั้งหมด? ลบ `data/state.json` (จะกลับไปเป็นโหมดรันครั้งแรก)


## Command Example

** /due **
<img width="1109" height="645" alt="image" src="https://github.com/user-attachments/assets/31c8bd4f-4ebb-43d3-945f-e9920e577758" />

** /checknow **
<img width="1105" height="132" alt="image" src="https://github.com/user-attachments/assets/d43c4934-5668-4b1f-8034-22b17bcec8f5" />

** /recent **
<img width="1046" height="822" alt="image" src="https://github.com/user-attachments/assets/54af1d2d-ca6b-45cf-aa91-f95be0d291af" />






