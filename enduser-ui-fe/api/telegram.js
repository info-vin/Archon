export const config = {
  api: {
    bodyParser: {
      sizeLimit: '4.5mb',
    },
  },
};

const ALLOWED_METHODS = new Set([
  'sendMessage',
  'answerCallbackQuery',
  'getUpdates',
  'editMessageText',
  'editMessageCaption',
  'editMessageReplyMarkup',
  'setMessageReaction',
]);

export default async function handler(req, res) {
  // Add CORS headers just in case
  res.setHeader('Access-Control-Allow-Credentials', true);
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET,OPTIONS,PATCH,DELETE,POST,PUT');
  res.setHeader(
    'Access-Control-Allow-Headers',
    'X-CSRF-Token, X-Requested-With, Accept, Accept-Version, Content-Length, Content-MD5, Content-Type, Date, X-Api-Version'
  );

  if (req.method === 'OPTIONS') {
    return res.status(200).end();
  }

  if (req.method !== 'POST') {
    return res.status(405).json({ error: 'Method not allowed' });
  }

  try {
    const {
      bot_token,
      method,
      chat_id,
      text,
      parse_mode,
      disable_web_page_preview,
      reply_markup,
      voice_base64,
      photo_base64,
      document_base64,
      video_base64,
      caption,
      filename,
      duration,
      title,
      performer,
      message_id,
      reaction,
      callback_query_id,
      show_alert,
      offset,
      timeout,
      limit,
    } = req.body || {};

    if (!bot_token) {
      return res.status(400).json({ error: 'Missing bot_token' });
    }

    // 1. Media upload (sendVoice / sendPhoto / sendDocument / sendVideo)
    const mediaSpec = video_base64
      ? { b64: video_base64, endpoint: 'sendVideo', field: 'video', mime: 'video/mp4', defName: 'promo_15s.mp4' }
      : document_base64
        ? { b64: document_base64, endpoint: 'sendDocument', field: 'document', mime: 'application/pdf', defName: 'briefing.pdf' }
        : photo_base64
          ? { b64: photo_base64, endpoint: 'sendPhoto', field: 'photo', mime: 'image/png', defName: 'report_card.png' }
          : voice_base64
            ? { b64: voice_base64, endpoint: 'sendVoice', field: 'voice', mime: 'audio/wav', defName: 'briefing.wav' }
            : null;

    if (mediaSpec) {
      if (!chat_id) {
        return res.status(400).json({ error: 'Missing chat_id' });
      }
      const url = `https://api.telegram.org/bot${bot_token}/${mediaSpec.endpoint}`;
      const mediaBuffer = Buffer.from(mediaSpec.b64, 'base64');
      const formData = new FormData();
      formData.append('chat_id', String(chat_id));
      if (caption) {
        formData.append('caption', String(caption));
      }
      if (parse_mode) {
        formData.append('parse_mode', String(parse_mode));
      }
      if (reply_markup) {
        formData.append('reply_markup', typeof reply_markup === 'string' ? reply_markup : JSON.stringify(reply_markup));
      }
      if (duration !== undefined && duration !== null) {
        formData.append('duration', String(duration));
      }
      if (title) {
        formData.append('title', String(title));
      }
      if (performer) {
        formData.append('performer', String(performer));
      }
      const blob = new Blob([mediaBuffer], { type: mediaSpec.mime });
      formData.append(mediaSpec.field, blob, filename || mediaSpec.defName);

      const response = await fetch(url, { method: 'POST', body: formData });
      const data = await response.json();
      return res.status(response.status).json(data);
    }

    // 2. Allowlisted Telegram Bot API methods (sendMessage, answerCallbackQuery, getUpdates)
    const targetMethod = method || 'sendMessage';
    if (!ALLOWED_METHODS.has(targetMethod)) {
      return res.status(400).json({ error: `Unsupported Telegram method: ${targetMethod}` });
    }

    let forwardPayload = {};
    if (targetMethod === 'sendMessage') {
      if (!chat_id || !text) {
        return res.status(400).json({ error: 'Missing chat_id or text' });
      }
      forwardPayload = { chat_id, text };
      if (parse_mode) forwardPayload.parse_mode = parse_mode;
      if (typeof disable_web_page_preview === 'boolean') {
        forwardPayload.disable_web_page_preview = disable_web_page_preview;
      }
      if (reply_markup) forwardPayload.reply_markup = reply_markup;
    } else if (targetMethod === 'answerCallbackQuery') {
      if (!callback_query_id) {
        return res.status(400).json({ error: 'Missing callback_query_id' });
      }
      forwardPayload = { callback_query_id };
      if (text) forwardPayload.text = text;
      if (typeof show_alert === 'boolean') forwardPayload.show_alert = show_alert;
    } else if (targetMethod === 'getUpdates') {
      if (typeof offset === 'number') forwardPayload.offset = offset;
      if (typeof timeout === 'number') forwardPayload.timeout = timeout;
      if (typeof limit === 'number') forwardPayload.limit = limit;
    } else if (targetMethod === 'editMessageText' || targetMethod === 'editMessageCaption' || targetMethod === 'editMessageReplyMarkup') {
      if (!chat_id || message_id === undefined) {
        return res.status(400).json({ error: 'Missing chat_id or message_id' });
      }
      forwardPayload = { chat_id, message_id };
      if (targetMethod === 'editMessageText' && text) forwardPayload.text = text;
      if (targetMethod === 'editMessageCaption' && caption) forwardPayload.caption = caption;
      if (parse_mode) forwardPayload.parse_mode = parse_mode;
      if (reply_markup) forwardPayload.reply_markup = reply_markup;
    } else if (targetMethod === 'setMessageReaction') {
      if (!chat_id || message_id === undefined) {
        return res.status(400).json({ error: 'Missing chat_id or message_id' });
      }
      forwardPayload = { chat_id, message_id, reaction: reaction || [] };
    }

    const url = `https://api.telegram.org/bot${bot_token}/${targetMethod}`;
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(forwardPayload),
    });

    const data = await response.json();
    return res.status(response.status).json(data);
  } catch (error) {
    console.error('[Vercel Proxy] Error forwarding to Telegram:', error);
    return res.status(500).json({ error: error.message || 'Internal Server Error' });
  }
}
