import os
from pwn import remote

io = remote(os.environ["CHALLENGE_HOST"], int(os.environ["CHALLENGE_PORT"]))
io.sendlineafter(b"? ", b"please")
print(io.recvline().decode().strip())
io.close()
