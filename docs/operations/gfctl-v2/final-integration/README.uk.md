# GFCTL v2 · локальний кандидат

**Частково готово, є блокери.** П'ять наскрізних демонстрацій залишаються заблокованими. Для встановленої кваліфікації потрібні перевірені офлайн-пакети Ubuntu, підписані маніфести, той самий кваліфікований образ GF3 та окремі сховище й керування правом запису. Три лабораторні VM залишені у попередньому стані.

## Повторення

Використовуйте Python 3.11+ у Windows або Linux. Для інтерактивного DEMO встановіть Textual із зафіксованих офлайн-залежностей у віртуальне середовище. З checkout:

```powershell
$env:PYTHONPATH = 'tools/gfctl'
py -3.11 -m gfctl demo
py -3.11 -B -m unittest discover -s tools/gfctl/tests -p 'test_installed*.py'
py -3.11 -B -m unittest discover -s tools/gfctl/tests -p 'test_public_host_commands.py'
```

У Linux використайте PYTHONPATH=tools/gfctl та python3.11 замість py -3.11. Встановлення лише у підтвердженому disposable LAB за вимогами ролі. До production звернення не здійснювали.

[Матриця](matrix.json).
