# AI CMO

AiCMO is an open source AI search optimization platform. It helps companies to monitor and optimize their brand
visibility in AI tools like ChatGPT, and Gemini. AiCMO can be self-hosted in minutes and is battle-tested.

## ✨ Core Features

- Monitor brand visibility in major AI tools
- Get competitor insights
- Spot authoritative sources in your domain
- Generate recommendations to improve brand visibility

## 📦 Deployment

### AI CMO Cloud

Managed deployment by the AI CMO team, generous free-tier, no credit card required.

[AI CMO Cloud](https://getaicmo.com/)

### Self-hosting

Run AiCMO on your own infrastructure. You will need a Vertex AI credentials (Service Account) file and an OpenAI API key.

1. Clone the repository
```bash
# Clone the repository
git clone https://github.com/AICMO/ai-cmo.git

# Navigate to the backend directory
cd ai-cmo/backend
```

2. Copy your Vertex AI credentials (Service Account) file to the root of the 
backend directory and name it `vertex_credentials.json`.

3. Create .env.local file in the backend directory and add the following variables:

```bash
AC_OPENAI_API_KEY=your_openai_api_key
```

4. Run the following command to start the AiCMO:
```
docker compose up -d
```

5. Open http://localhost:8081 in your browser to access the AiCMO frontend.
