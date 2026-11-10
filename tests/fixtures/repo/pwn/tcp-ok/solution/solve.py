import os
from pwn import remote

io = remote(os.environ["CHALLENGE_HOST"], int(os.environ["CHALLENGE_PORT"]))
io.sendlineafter(b"? ", b"please")
print(io.recvline().decode().strip())
io.close()

# CI also passes HOST PORT as arguments (spec section 2)
import sys
assert sys.argv[1:] == [os.environ["CHALLENGE_HOST"], os.environ["CHALLENGE_PORT"]], sys.argv
