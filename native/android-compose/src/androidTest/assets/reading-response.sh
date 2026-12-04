#!/system/bin/sh
# On the disposable AVD, serve this fixture at the chosen test model's loopback port:
# toybox nc -s 127.0.0.1 -p 8110 -L sh /data/local/tmp/reading-response.sh
length=0
while IFS= read -r line; do
  line=$(printf %s "$line" | tr -d '\r')
  [ -z "$line" ] && break
  case "$line" in [Cc]ontent-[Ll]ength:*) length=${line#*: };; esac
done
[ "$length" -gt 0 ] && head -c "$length" >/dev/null
printf 'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n'
printf %s 'data: {"choices": [{"index": 0, "delta": {"role": "assistant", "reasoning_content": "先把两个相邻时刻的位置变化写下来。\n\n接下来缩短时间间隔，比较每次得到的速度。\n\n用一个具体例子说明极限。"}, "finish_reason": null}]}

'
sleep 9
printf %s 'data: {"choices": [{"index": 0, "delta": {"content": "**平均速度看一段路，瞬时速度看一个时刻。**\n\n骑车经过路口时，车上的速度表显示此刻的速度。如果只知道全程的距离和用时，就只能算出全程的平均速度。\n\n时间间隔越短，这一小段路的平均速度就越接近那个时刻的瞬时速度。"}, "finish_reason": null}]}

'
printf %s 'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}

data: [DONE]

'
