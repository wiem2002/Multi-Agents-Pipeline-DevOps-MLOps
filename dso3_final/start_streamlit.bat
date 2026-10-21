@echo off
cd /d "%~dp0"
pip install -q -r requirements_streamlit.txt
if not exist ws50 python simulate.py --workdir ws50 --seed 7 --rounds 10
streamlit run app_streamlit.py
