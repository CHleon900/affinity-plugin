from PIL import ImageGrab
im = ImageGrab.grab(bbox=(1400, 900, 1620, 1000), all_screens=True)
im = im.resize((im.width*2, im.height*2))
out = r'D:\02-Projects\dshplace\affinity-plugin\tmp\ball_zoom.png'
im.save(out)
print(out, im.size)