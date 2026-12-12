import time
print("stateful bot up", flush=True)
n = 0
while True:
    n += 1
    with open("state.txt", "a") as fh:
        fh.write("tick %d\n" % n)
    print("tick", n, flush=True)
    time.sleep(2)
