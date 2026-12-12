"""بوت تجريبي بسيط: بيطبع نبضة كل 3 ثواني عشان تشوف إنه عايش."""
import time

print("hello from demo bot", flush=True)
while True:
    print(time.strftime("%H:%M:%S"), "tick", flush=True)
    time.sleep(3)
