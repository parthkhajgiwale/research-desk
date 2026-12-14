# Research Desk

A local multi-agent web research app with verified citations and a fact-check mode. Built with Django, Agno and a small local model through Ollama. Every claim is checked against the page it cites, and the fact-checker can answer "Not enough evidence".

## Requirements
- Python 3.10 or newer
- [Ollama](https://ollama.com)

## Setup
```bash
git clone https://github.com/YOUR-USERNAME/research-desk.git
cd research-desk

python -m venv venv
venv\Scripts\activate          # macOS/Linux: source venv/bin/activate

pip install -r requirements.txt
ollama pull qwen2.5:1.5b
python manage.py runserver
```
Open http://127.0.0.1:8000. Stop with Ctrl+C.

## Bigger model (optional)
```bash
ollama pull qwen2.5:7b
set OLLAMA_MODEL=qwen2.5:7b    # macOS/Linux: export OLLAMA_MODEL=qwen2.5:7b
```

## Note
Built for local use. Add authentication and rate limiting before hosting it publicly.
