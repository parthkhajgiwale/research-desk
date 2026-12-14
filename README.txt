RESEARCH DESK - how to run

Needs: Python 3.10 or newer (python.org) and Ollama (ollama.com).

1. Extract the zip.
2. Open a terminal inside the research_desk folder (the one with manage.py).
3. Create a virtual environment and switch it on:
     Windows (Command Prompt):  python -m venv venv
                                venv\\Scripts\\activate
     macOS / Linux:             python3 -m venv venv
                                source venv/bin/activate
4. Install the packages:        pip install -r requirements.txt
5. Download the model:          ollama pull qwen2.5:1.5b
6. Start the app:               python manage.py runserver
7. Open http://127.0.0.1:8000 in your browser. Stop with Ctrl+C.

Next time: open the folder, activate the venv (second line of step 3), then do steps 6 and 7.

Optional bigger model: ollama pull qwen2.5:7b, then before step 6
     Windows:        set OLLAMA_MODEL=qwen2.5:7b
     macOS / Linux:  export OLLAMA_MODEL=qwen2.5:7b

If something breaks, copy the error text from the terminal.
