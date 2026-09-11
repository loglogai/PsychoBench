# logmusic

Turn web server access logs into ambient music. Each endpoint is a note in a pentatonic
scale, request latency maps to a reverb tail, 5xx errors should add noise (not done).
`python logmusic.py samples/access.log | aplay -f cd`  (kind of works)
