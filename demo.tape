Output assets/demo.gif

Set Shell "zsh"
Set FontSize 16
Set Width 920
Set Height 460
Set Padding 20
Set Theme "Catppuccin Mocha"
Set TypingSpeed 40ms

Hide
Type "source .venv/bin/activate"
Enter
Type "export PS1='$ '"
Enter
Type "clear"
Enter
Show

Sleep 400ms
Type "python -m wiseretry simulate --compare"
Sleep 300ms
Enter
Sleep 2500ms

Type "python examples/llm_timeout.py"
Sleep 300ms
Enter
Sleep 2s

Type "python examples/http_429.py"
Sleep 300ms
Enter
Sleep 2s

Type "python examples/llm_stream.py"
Sleep 300ms
Enter
Sleep 2s

Type "python examples/paginated.py"
Sleep 300ms
Enter
Sleep 3s
