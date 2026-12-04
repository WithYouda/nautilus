-- Synthetic UI fixture for a disposable AVD. The host seeds this with the app stopped.
.bail on
PRAGMA foreign_keys=ON;
BEGIN;
INSERT INTO conversation (id,identity_id,title,title_source,title_generation_status,last_message_at,created_at,updated_at)
SELECT 'immersive-motion-lesson', i.id, '从速度表理解瞬时速度', 'manual','idle',
       strftime('%Y-%m-%dT%H:%M:%fZ','now'), strftime('%Y-%m-%dT%H:%M:%fZ','now'), strftime('%Y-%m-%dT%H:%M:%fZ','now')
FROM local_identity i LEFT JOIN conversation c ON c.identity_id=i.id AND c.deleted_at IS NULL
GROUP BY i.id ORDER BY count(c.id) DESC, i.id LIMIT 1;

WITH turns(sequence,role,body,thought) AS (VALUES
  (1,'user','为什么速度表显示的是瞬时速度？',''),
  (2,'assistant','**平均速度看一段路，瞬时速度看一个时刻。**

骑车经过路口时，车上的速度表显示的是此刻的速度。如果只知道全程的距离和用时，就只能算出全程的平均速度。

试着记录每隔一秒的位置变化。用一秒内的位移除以这一秒，得到的是这段时间的平均速度。

把时间间隔从一秒逐步缩短到半秒、十分之一秒。时间间隔越短，这一小段路上的平均速度就越接近那个时刻的瞬时速度。','先从骑车时低头看速度表的经历说起，把全程与瞬时区分开来。'),
  (3,'user','那位移、速度与加速度，在图像上怎么联系起来？',''),
  (4,'assistant','**从图像读懂运动**

这四个概念可以放在同一条「求导与积分」阶梯上。从图像看，就是看斜率和看面积。

**从位移看速度**

连接位置图上两个时刻的点，两点间的割线斜率是平均速度。固定第一个点，让第二个点沿曲线趋近它，割线逐渐贴合切线。此时的切线斜率就是瞬时速度。

**从速度看加速度**

加速度描述速度变化得有多快。速度图上某一点的切线斜率，就是这个时刻的加速度。

**从面积找回位移**

速度与时间轴之间的有向面积表示位移。曲线在时间轴上方时贡献正位移，下方时贡献负位移。两部分抵消后得到的是净位移。

**从竖直上抛看易错点**

球在最高点时，速度为零。重力仍然存在，所以加速度仍然朝下。一个量此刻为零，不能说明它在这一刻的变化率为零。',
'先把位移、速度与加速度按顺序排好。

位置图上的割线斜率给出平均速度，切线斜率给出瞬时速度。可以先写出两个时刻的位置，再让时间间隔缩小。

接着换成速度图。速度随时间的切线斜率表示加速度，而有向面积表示位置的变化。画出两张不同的图可以避免混读纵轴。

最后用竖直上抛作检验：最高点速度等于零，加速度却仍然向下。这个例子可以把当前状态与变化率的区别说清楚。'))
INSERT INTO message(id,conversation_id,sequence,role,content,reasoning_content,created_at,updated_at)
SELECT 'immersive-turn-' || sequence,'immersive-motion-lesson',sequence,role,body,thought,c.created_at,c.updated_at
FROM turns CROSS JOIN conversation c WHERE c.id='immersive-motion-lesson';

INSERT INTO ai_run(id,identity_id,conversation_id,status,request_message_id,response_message_id,config_snapshot_json,created_at,updated_at)
SELECT 'immersive-run-'||m.sequence,c.identity_id,c.id,'succeeded','immersive-turn-'||(m.sequence-1),m.id,
       json_object('model','Nautilus',
         'source_scope',json_object('mode','reference','materials',json_array(json_object('title','运动学讲义'))),
         'generation_trace',json_object('elapsed_ms',14500,'parts', json_array(json_object(
          'type','reasoning','status','succeeded','duration_ms',14500,'text',m.reasoning_content)))),
       m.created_at,m.updated_at
FROM message m JOIN conversation c ON c.id=m.conversation_id
WHERE c.id='immersive-motion-lesson' AND m.role='assistant';
UPDATE message SET ai_run_id='immersive-run-'||sequence WHERE conversation_id='immersive-motion-lesson' AND role='assistant';
COMMIT;
