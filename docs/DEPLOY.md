# Deploying NeuroRoute: API on AWS EC2, frontend on Vercel, your own domain

```
 browser ──► https://yourdomain.com        Vercel: the static page (neuroroute/frontend)
    │
    └──────► https://api.yourdomain.com    EC2: Caddy (HTTPS) ► API ► Redis, Qdrant, PostgreSQL
```

Replace `yourdomain.com` with your domain everywhere below. You need:

- an AWS account, a Vercel account (free plan is fine) and the GitHub repository;
- access to your domain's DNS settings (GoDaddy, Namecheap, Hostinger, Cloudflare, Route 53, …);
- your model API keys (the same ones as in your local `.env`).

The order matters: point `api.yourdomain.com` at the server **before** starting it, so the HTTPS
certificate can be issued.

---

## Part 1: the API on EC2

### 1. Launch the server

In the AWS console, go to **EC2**, then **Launch instance**:

| Setting | Value |
|---|---|
| Name | `neuroroute-api` |
| Image | Ubuntu Server 24.04 LTS (64-bit x86) |
| Instance type | `t3.small` (2 GB RAM). Use `t3.medium` if you switch to the sentence-transformers embedder or the cross-encoder reranker. `t3.micro` is too small for Redis + Qdrant + PostgreSQL + the API. |
| Key pair | Create one, e.g. `neuroroute`, and keep the `.pem` file safe |
| Storage | 20 GB gp3 |
| Security group | SSH (22) from **My IP**, HTTP (80) from anywhere, HTTPS (443) from anywhere |

Do not open 6379, 6333, 5432 or 8000. Only Caddy (80/443) is meant to be public.

### 2. Give it a fixed address

**EC2 → Elastic IPs → Allocate**, then **Actions → Associate** it with `neuroroute-api`.
Without this the server's IP changes after a stop/start and your domain breaks.

### 3. Point `api.yourdomain.com` at it

At your DNS provider add:

| Type | Name | Value |
|---|---|---|
| A | `api` | your Elastic IP |

On Cloudflare, set this record to **DNS only** (grey cloud). Check it from your laptop; it should print the Elastic IP:

```powershell
nslookup api.yourdomain.com
```

### 4. Connect and install Docker

```powershell
ssh -i C:\path\to\neuroroute.pem ubuntu@YOUR_ELASTIC_IP
```

On the server:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
# 2 GB of swap so builds and the vector DB don't run out of memory on a small instance
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
exit
```

Log in again (`ssh ...` as above) so the `docker` group applies.

**Amazon Linux 2023 instead of Ubuntu:** log in as `ec2-user`, not `ubuntu`, and install with:

```bash
sudo dnf install -y docker git && sudo systemctl enable --now docker && sudo usermod -aG docker ec2-user
P=/usr/local/lib/docker/cli-plugins && sudo mkdir -p $P
sudo curl -fsSL -o $P/docker-compose https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64
BX=$(curl -fsSLI -o /dev/null -w '%{url_effective}' https://github.com/docker/buildx/releases/latest | sed 's#.*/tag/##')
sudo curl -fsSL -o $P/docker-buildx "https://github.com/docker/buildx/releases/download/${BX}/buildx-${BX}.linux-amd64"
sudo chmod +x $P/docker-compose $P/docker-buildx
```

(The swap commands above work the same.) Amazon Linux's default disk is 8 GB, which is too small
for the images: raise it to 20 GB under **EC2 → Volumes → Modify volume**; the root filesystem grows
by itself after a reboot.

### 5. Get the code

```bash
git clone https://github.com/SMIT-LIMBASIYA/NeuroRoute-Adaptive-AI-Inference-Architecture-for-a-Generic-Chatbot.git neuroroute
cd neuroroute
git checkout main        # or the branch you deploy, e.g. feature/neuroroute-pipeline
```

For a private repository, use a GitHub personal access token as the password, or add a deploy key.

### 6. Create `.env` on the server

Either copy your local one from your laptop (PowerShell, from the project folder):

```powershell
scp -i C:\path\to\neuroroute.pem .env ubuntu@YOUR_ELASTIC_IP:~/neuroroute/.env
```

or start from the example on the server: `cp .env.example .env && nano .env`.

Then make sure these are set in the server's `.env`:

```bash
NEUROROUTE_MODE=live
NEUROROUTE_ADMIN_TOKEN=...        # long random value: openssl rand -hex 32
POSTGRES_PASSWORD=...             # long random value: openssl rand -hex 24
API_DOMAIN=api.yourdomain.com
NEUROROUTE_CORS_ORIGINS=https://yourdomain.com,https://www.yourdomain.com,https://your-project.vercel.app
NEUROROUTE_DAILY_BUDGET_USD=2     # caps the model tier once a day's spend passes the limit
NEUROROUTE_SERVE_UI=0             # API only; the page is served by Vercel, not by this server
# plus your model keys (OPENROUTER_API_KEY / ANTHROPIC_API_KEY / XAI_API_KEY) and NEUROROUTE_LLM if you use it
```

The dashboard's request log is always kept in the Postgres container (the compose file sets
`NEUROROUTE_LOGS=postgres`), so it is the same for every visitor and survives restarts and rebuilds.

`REDIS_URL`, `QDRANT_URL` and `DATABASE_URL` can stay as they are: the compose file sets the right
values for the containers. You fill in the real Vercel address in Part 3.

### 7. Start everything

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env up -d --build
docker compose -f deploy/docker-compose.prod.yml --env-file .env ps
```

The first build takes a few minutes. All five services should show `running`.

### 8. Load the knowledge base into Qdrant

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env exec api python -m neuroroute.ops.seed --reset --with-faqs
```

Run this again whenever you change `docs/kb/*.md` (after `git pull` and a rebuild).

PostgreSQL starts with the tables from `sql/schema.sql` but no demo users, so questions about
"my registrations" or "my tickets" find no records until you add rows (the offline demo has them built in).

### 9. Check the API

```bash
curl https://api.yourdomain.com/config
```

You should get JSON with `"mode": "live"`. If not, read the logs:

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env logs --tail 100 api caddy
```

---

## Part 2: the frontend on Vercel

1. Commit and push your code to GitHub.
2. On vercel.com: **Add New → Project**, import the repository.
3. Settings on the import screen:
   - **Root Directory:** `neuroroute/frontend`
   - **Framework Preset:** Other (build and output come from `vercel.json`)
   - **Environment Variables:** `NEUROROUTE_API_URL` = `https://api.yourdomain.com`
4. **Deploy.** The build writes `config.js` so the page calls your API. If
   `NEUROROUTE_API_URL` is missing or not `https://`, the build stops and says so.
5. Vercel deploys the repository's default branch (`main`) to production. If your code is on
   another branch, merge it into `main` or change **Settings → Git → Production Branch**.

You now have `https://your-project.vercel.app`.

### Connect your domain to Vercel

**Project → Settings → Domains**, add `yourdomain.com` and `www.yourdomain.com`. Vercel then shows
the DNS records to create at your DNS provider. Copy them exactly as shown. They usually are:

| Type | Name | Value |
|---|---|---|
| A | `@` | `76.76.21.21` |
| CNAME | `www` | `cname.vercel-dns.com` |

Vercel issues the HTTPS certificate by itself once DNS has updated (minutes, sometimes up to a few hours).

---

## Part 3: connect the two

The browser only lets the page call the API if the API lists the page's address. On the server,
set the real addresses (no trailing slash) in `.env`:

```bash
NEUROROUTE_CORS_ORIGINS=https://yourdomain.com,https://www.yourdomain.com,https://your-project.vercel.app
```

and restart the API:

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env up -d --force-recreate api
```

Open `https://yourdomain.com`, ask a question, then paste your admin token in the header and press
**Save** to open Dashboard, Evaluation and Knowledge.

---

## Updating later

API (on the server):

```bash
cd ~/neuroroute && git pull
docker compose -f deploy/docker-compose.prod.yml --env-file .env up -d --build
```

Frontend: push to GitHub and Vercel redeploys. When you change anything in `neuroroute/frontend`,
also bump `V` in `index.html` so browsers fetch the new files.

## Before you share the link

- **Login is a demo.** The user picker sends `X-User-Id` / `X-User-Role` headers, so anyone can act as
  any demo user or as staff. That is fine for the sample data; put real authentication in front
  before storing real people's records (see `neuroroute/api/deps.py`).
- **Questions cost money.** Anyone with the link can send questions to your live models. Keep
  `NEUROROUTE_DAILY_BUDGET_USD` set, and set a monthly spend limit at OpenRouter or each provider.
- **Admin token.** Use a long random value. It is kept only in the browser tab's session storage.
- **Backups.** Records and request logs live in the `pg_data` volume:
  `docker compose -f deploy/docker-compose.prod.yml --env-file .env exec postgres pg_dump -U neuroroute neuroroute > backup.sql`

## Troubleshooting

| What you see | Cause and fix |
|---|---|
| Browser console: "blocked by CORS policy" | The page's exact address (https, no trailing slash) is missing from `NEUROROUTE_CORS_ORIGINS`. Add it and recreate `api`. |
| Vercel build fails: "Set NEUROROUTE_API_URL" | Add the variable in Vercel (Settings → Environment Variables) and redeploy. |
| `curl https://api...` fails, Caddy log mentions ACME or challenge | DNS for `api` doesn't point at the Elastic IP yet, port 80 is closed, or Cloudflare proxy is on. Fix it, then `docker compose ... restart caddy`. |
| Page loads but every answer fails with 5xx | `docker compose ... logs api`: usually a missing model key in `.env`. |
| Answers say nothing was found | The knowledge base wasn't seeded. Run step 8. |
| Dashboard says "admin token required" | Paste `NEUROROUTE_ADMIN_TOKEN` in the header and press Save. |
| Steps don't appear live while answering | Make sure requests go through Caddy (`deploy/Caddyfile` has `flush_interval -1`) and not through another proxy that buffers. |
