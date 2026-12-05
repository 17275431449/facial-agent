import { useEffect, useState } from 'react';
import { Button, Spin } from 'antd';
import { readPhoto } from './api';

export function PrivatePhoto({ jobId, conversationId, mediaId, label }: { jobId: string; conversationId: string; mediaId: string; label: string }) {
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  const [extension, setExtension] = useState('jpg');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController(); let objectUrl = '';
    setUrl(''); setError('');
    void readPhoto(jobId, conversationId, mediaId, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob); setExtension(blob.type === 'image/png' ? 'png' : 'jpg'); setUrl(objectUrl);
    }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [jobId, conversationId, mediaId, attempt]);
  return <div className="private-photo">
    {url ? <><a href={url} target="_blank" rel="noreferrer"><img src={url} alt={label} /></a>
      <a className="photo-download" href={url} download={`${label}.${extension}`}>下载图片</a></>
      : error ? <div role="status"><p>{error}</p><Button size="small" onClick={() => setAttempt(value => value + 1)}>重试图片</Button></div>
        : <Spin aria-label="正在读取照片" />}
  </div>;
}
