"""Persist and validate hand-drawn label boxes for a specific figure version."""


def saved_label_boxes(conn, image_key):
    rows = conn.execute("""SELECT key,x,y,w,h FROM word_label_boxes
                           WHERE scope=? AND record_id=? AND path=? AND image_version=?""", image_key)
    return [dict(row, manual=True) for row in rows]


def save_label_box(conn, image_key, body, document):
    if body.get('version') != image_key[-1]:
        raise ValueError('当前附图已变更，请刷新后再框选。')
    key = body.get('key')
    rows = document['description']+[p for c in document['claims'] for p in c['paragraphs']]
    if not any(['part',key] == s[1:] for row in rows for s in row['segments']):
        raise ValueError('正文中没有这个标号。')
    values = [body.get(name) for name in ('x','y','w','h')]
    if any(type(value) not in (int,float) or not 0 <= value <= 1 for value in values):
        raise ValueError('标号框坐标无效。')
    x,y,w,h = values
    if w<=0 or h<=0 or x+w>1.000000001 or y+h>1.000000001:
        raise ValueError('请在附图范围内框选标号。')
    conn.execute("""INSERT INTO word_label_boxes(scope,record_id,path,image_version,key,x,y,w,h)
                    VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,record_id,path,image_version,key)
                    DO UPDATE SET x=excluded.x,y=excluded.y,w=excluded.w,h=excluded.h""",
                 (*image_key,key,x,y,w,h))
    return {'key':key,'x':x,'y':y,'w':w,'h':h,'manual':True}
