---
inclusion: always
---

# Deploy ESG Intelligence Platform (branch `main-agentcore`)

Aturan saat memberi user perintah deploy untuk repo ini. User memakai **Windows PowerShell**, repo ada di folder
**OneDrive**, backend di account `061039769766` region `us-east-1`. User yang menjalankan deploy, bukan agent.

## 1. Selalu berikan blok perintah lengkap

Jangan hanya memberi `cdk deploy`. Setiap instruksi deploy backend harus berisi urutan ini, dimulai dari folder
`esg-chat-app` (root repo):

```powershell
git pull origin main-agentcore
cd esg-reporting-poc
.\infra\.venv\Scripts\Activate.ps1
python scripts\build_all.py
```

Lanjut ke `cdk deploy` **hanya** jika baris terakhir `build_all.py` adalah `all artifacts ready`. Jika build error,
jangan deploy: CDK akan meng-zip folder yang setengah kosong dan Lambda menolak ("Uploaded file must be a non-empty zip").

```powershell
cd infra
$CDKOUT = "$env:USERPROFILE\Downloads\cdkout-esg"
$APP = "https://esg.tmi.tokaicom-mitra.co.id"   # custom domain; sign-in, CORS and the platform stack all use it
cdk deploy <STACK...> --app "python app.py" -c appUrl=$APP --output $CDKOUT
```

Wajib di setiap `cdk deploy`:
- `--app "python app.py"`: `cdk.json` memanggil `python3`, yang di Windows membuka Microsoft Store (error 9009).
- `-c appUrl=$APP`: juga saat hanya men-deploy `EsgFoundationStack`. Tanpa ini `EsgPlatformStack` tidak di-synth dan CDK
  mencoba menghapus export Knowledge Base yang dipakai platform stack, lalu rollback.
- `--output $CDKOUT`: `cdk.out` di dalam OneDrive gagal dengan EPERM.

## 2. Kapan `build_all.py` perlu

Selalu jalankan sebelum men-deploy `EsgFoundationStack`, `EsgDataStack` atau `EsgPlatformStack` setelah ada perubahan
kode Python, layer, atau kode agent. Script ini menyiapkan `build/lambda-stage`, layer (docx/pptx/matplotlib, boto3,
pg8000), `gluelib` dan `agent.zip`. Hanya boleh dilewati jika yang berubah murni frontend.

## 3. Stack mana yang di-deploy

| Yang berubah | Stack |
|---|---|
| `lambda\validate_input`, `athena_query`, `section_gen`, `validation`, `filter_sections`, `assembly_doc`, `glue_jobs\glue_job_*.py`, `step_functions\esg_orchestrator.asl.json`, `infra\stacks\foundation_stack.py` | `EsgFoundationStack` |
| `glue_jobs\esg_extract_rds.py`, `glue_jobs\esg_contracts.py`, `lambda\rds_seed`, `lambda\data_tools`, `lambda\data_adjust`, `step_functions\esg_data_sync.asl.json` | `EsgDataStack` |
| `agentcore\`, `lambda\platform_api`, `lambda\agent_trigger`, `step_functions\esg_ghg_inventory.asl.json`, `infra\stacks\platform_stack.py` | `EsgPlatformStack` |
| `lambda\_shared` | semua stack yang memakai modul yang berubah (paling aman: `EsgFoundationStack EsgDataStack EsgPlatformStack`) |
| `esg-chat-app-react\` (frontend) | tidak perlu CDK: Amplify build otomatis dari push |
| `infra\stacks\frontend_stack.py` (Amplify app, variabel `VITE_*`, domain custom) | `EsgFrontendStack`, deploy bersama `EsgPlatformStack` dengan `-c amplifyRepo=<url repo GitHub> -c customDomain=esg.tmi.tokaicom-mitra.co.id`; lalu `.\scripts\esg-dns.ps1` sekali |

Beberapa stack bisa dalam satu perintah, misalnya `cdk deploy EsgFoundationStack EsgPlatformStack ...`. CDK mengurutkan
sendiri (foundation dulu).

## 4. Venv

- Lokasi: `esg-reporting-poc\infra\.venv`. Aktifkan lagi di setiap jendela PowerShell baru; prompt menunjukkan `(.venv)`.
- Jika aktivasi diblokir: `Set-ExecutionPolicy -Scope Process Bypass`, lalu ulangi `Activate.ps1`.
- Jika venv belum ada (dari `esg-reporting-poc`):
  ```powershell
  python -m venv infra\.venv
  .\infra\.venv\Scripts\Activate.ps1
  pip install -r infra\requirements.txt
  ```
- `pip install` hanya perlu diulang jika `infra\requirements.txt` berubah.

## 5. Masalah yang sudah dikenal

| Gejala | Langkah |
|---|---|
| `build_all.py`: `FileExistsError` / "is locked" | Pause OneDrive (ikon OneDrive → Settings → Pause syncing), hapus `build\lambda-stage` dan `build\agent_pkg`, jalankan build lagi |
| `git pull` bilang "Already up to date" padahal ada commit baru | Branch lokal mengikuti remote lain: `git pull origin main-agentcore` dan `git branch -u origin/main-agentcore` |
| Rollback "Cannot delete export ... in use by EsgPlatformStack" | Lupa `-c appUrl=$APP` |
| CDK minta konfirmasi perubahan IAM | User ketik `y` (atau tambahkan `--require-approval never` jika user memintanya) |

## 6. Setelah deploy

- Frontend: cek build Amplify memakai commit terbaru (app id berubah setiap create ulang, ambil dari nama):
  `$appId = aws amplify list-apps --region us-east-1 --query "apps[?name=='esg-intelligence'].appId | [0]" --output text` lalu
  `aws amplify list-jobs --app-id $appId --branch-name main-agentcore --max-results 1 --region us-east-1 --query "jobSummaries[0].[commitId,status]"`.
  Jika belum, `aws amplify start-job --app-id $appId --branch-name main-agentcore --job-type RELEASE --region us-east-1`.
- Perubahan pada pembuatan laporan hanya berlaku untuk laporan yang di-generate ulang.
- Sebutkan ke user apa yang belum diverifikasi, dan minta log CloudFormation atau Lambda jika deploy gagal.

## 7. Hapus semua / deploy dari nol

- Semua resource ESG bisa dihapus dan dibuat lagi dari repo: urutan deploy ada di `README.md` bagian "Deploy again from zero (read this first)".
- Hapus: `scripts\teardown-inventory.ps1` (read only, simpan konfigurasi) lalu `scripts\teardown-esg.ps1 -BackupDir <folder>` (dry run) dan
  `-Execute` (tanya YES per fase). Jangan menjalankan `-Execute` tanpa persetujuan eksplisit user. Hanya resource ESG yang disentuh; daftar
  yang diizinkan ada di `scripts\esg-aws.ps1`. Secret `esg/amplify-github-token` (input untuk Amplify) dipertahankan kecuali `-IncludeGithubToken`.

