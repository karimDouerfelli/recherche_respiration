with open(r'C:\Users\kaoue67\recherche_respiration\pcbs\projet_nrf52811_hj180imh11\Board1\PCB1.pcbdoc', 'rb') as f:
    data = f.read()

import re
matches = [m.start() for m in re.finditer(b'P0.21|RESET|Pad', data)]
for pos in matches[:20]:
    snippet = data[max(0, pos-30):pos+70]
    clean = ''.join(chr(b) if 32 <= b <= 126 else ' ' for b in snippet)
    print(clean)
