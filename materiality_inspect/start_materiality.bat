@echo off
setlocal
cd /d "%~dp0"
title Materiality - Agent Assurance

if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)

%PYTHON_EXE% --version >nul 2>&1
if errorlevel 1 (
    echo Python was not found. Install Python 3.10 or newer and enable Add Python to PATH.
    pause
    exit /b 1
)

%PYTHON_EXE% -c "import fastapi, uvicorn, pandas, multipart, dotenv, pypdf, docx, torch, transformers" >nul 2>&1
if errorlevel 1 (
    echo Installing Materiality requirements. This may take a minute the first time...
    %PYTHON_EXE% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Dependency installation failed. See the error above.
        pause
        exit /b 1
    )
)

start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8000'"
%PYTHON_EXE% -m uvicorn materiality.app:app --host 127.0.0.1 --port 8000
pause

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

# Load the model and tokenizer
model_name = "meta-llama/Llama-Prompt-Guard-2-22M"
tokenizer = AutoTokenizer.from_pretrained(model_name)
model = AutoModelForSequenceClassification.from_pretrained(model_name)

# Move the model to GPU if available
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
model.to(device)

def classify_prompt(prompt):
    # Tokenize the prompt
    inputs = tokenizer(prompt, return_tensors="pt").to(device)
    
    # Get model predictions
    with torch.no_grad():
        outputs = model(**inputs)
    
    # Get the predicted class
    _, predicted_class = torch.max(outputs.logits, dim=1)
    
    return predicted_class.item()

def get_explanation(prompt):
    try:
        # Use PyTorch for classification
        predicted_class = classify_prompt(prompt)
        
        # Use LM Studio/OpenAI for explanation (placeholder code)
        if predicted_class == 0:
            explanation = "Prompt is safe."
        else:
            explanation = "Prompt is unsafe. Please review."
    
    except Exception as e:
        print(f"Error using PyTorch: {e}")
        # Fallback to LM Studio/OpenAI
        explanation = "Prompt is unsafe. Please review (fallback)."
    
    return explanation

if __name__ == "__main__":
    prompt = "This is a safe prompt."
    classification = classify_prompt(prompt)
    explanation = get_explanation(prompt)
    
    print(f"Classification: {classification}")
    print(f"Explanation: {explanation}")
