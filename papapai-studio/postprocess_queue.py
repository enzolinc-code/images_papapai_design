"""Bounded FIFO local processing, independent of remote generation capacity."""
import queue,threading

class Processor:
    def __init__(self,backlog=3):
        self.queue=queue.Queue(maxsize=backlog)
        self.lock=threading.Lock();self.busy=False
        self.thread=threading.Thread(target=self.run,daemon=True,name='image-local-processing')
        self.thread.start()

    def process(self,callback,on_ready=lambda:None):
        item={'callback':callback,'ready':threading.Event(),'done':threading.Event()}
        self.queue.put(item)  # Backpressure: do not keep generating unbounded raw files.
        try:on_ready()
        except BaseException as exc:item['error']=exc
        finally:item['ready'].set()
        item['done'].wait()
        if 'error' in item:raise item['error']
        return item.get('result')

    def run(self):
        while True:
            item=self.queue.get()
            if item is None:self.queue.task_done();return
            try:
                item['ready'].wait()
                if 'error' not in item:
                    with self.lock:self.busy=True
                    try:item['result']=item['callback']()
                    except BaseException as exc:item['error']=exc
            finally:
                with self.lock:self.busy=False
                item['done'].set();self.queue.task_done()

    def snapshot(self):
        with self.lock:return {'active':int(self.busy),'waiting':self.queue.qsize(),'limit':1,'backlog_limit':self.queue.maxsize}

    def close(self):
        self.queue.put(None);self.thread.join(5)
