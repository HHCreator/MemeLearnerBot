@echo off
rem The bot looks at the memes it learned one phrase at a time and proposes which are one
rem meme, which are a branch of another, which templates are too wide, which turned-down
rem phrases share a pattern and which memes are everyday words; then the page opens.
rem Keep this window open until you click the finish button on the page.
cd /d "%~dp0"
py -m memelearner regroup %*
echo.
pause
