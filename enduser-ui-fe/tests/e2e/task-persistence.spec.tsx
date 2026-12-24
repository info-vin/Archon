import { screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, onTestFinished } from 'vitest';
import { renderApp } from './e2e.setup';
import { server } from '../../src/mocks/server';

describe('Task assignee round trip through MSW', () => {
    it('posts assignee_id and reloads the same task after remount', async () => {
        const payloads: Promise<unknown>[] = [];
        const recordPost = ({ request }: { request: Request }) => {
            if (request.method === 'POST' && new URL(request.url).pathname === '/api/tasks') {
                payloads.push(request.clone().json());
            }
        };
        server.events.on('request:start', recordPost);
        onTestFinished(() => { server.events.removeListener('request:start', recordPost); });
        const writes: Promise<unknown>[] = [];
        const reads: Promise<unknown>[] = [];
        const capture = ({ request, response }: { request: Request; response: Response }) => {
            if (new URL(request.url).pathname !== '/api/tasks') return;
            if (request.method === 'POST') writes.push(response.clone().json());
            if (request.method === 'GET') reads.push(response.clone().json());
        };
        server.events.on('response:mocked', capture);
        onTestFinished(() => { server.events.removeListener('response:mocked', capture); });
        const { unmount } = renderApp(['/dashboard']);
        await waitFor(() => expect(screen.queryByText(/Loading/i)).not.toBeInTheDocument(), { timeout: 10000 });

        const newTaskBtn = await screen.findByRole('button', { name: /New Task/i }, { timeout: 15000 });
        fireEvent.click(newTaskBtn);

        fireEvent.change(await screen.findByLabelText(/Title/i, {}, { timeout: 15000 }), { target: { value: 'Persist Test Task' } });
        
        fireEvent.click(await screen.findByRole('button', { name: /Due Date/i }, { timeout: 5000 }));
        fireEvent.click(await screen.findByRole('button', { name: /Tomorrow/i }, { timeout: 5000 }));
        fireEvent.click(screen.getByRole('button', { name: /CONFIRM SELECTION/i }));

        fireEvent.change(screen.getByLabelText(/Assignee/i), { target: { value: 'user-1' } });
        fireEvent.click(screen.getByRole('button', { name: /Create Task/i }));

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument(), { timeout: 10000 });
        expect(payloads).toHaveLength(1);
        expect(await payloads[0]).toMatchObject({ title: 'Persist Test Task', assignee_id: 'user-1' });
        expect(writes).toHaveLength(1);
        const envelope = await writes[0] as { message: string; task: { id: string } };
        expect(envelope.message).toBe('Task created successfully');
        const created = envelope.task;
        expect(created).toMatchObject({ id: expect.any(String), title: 'Persist Test Task', assignee_id: 'user-1' });
        expect(await screen.findByText('Persist Test Task', {}, { timeout: 15000 })).toBeInTheDocument();
        expect(await screen.findByTitle(/Alice/i, {}, { timeout: 15000 })).toBeInTheDocument();

        unmount();
        reads.length = 0;
        renderApp(['/dashboard']);
        await waitFor(() => expect(screen.queryByText(/Loading/i)).not.toBeInTheDocument(), { timeout: 10000 });
        
        expect(await screen.findByText('Persist Test Task', {}, { timeout: 15000 })).toBeInTheDocument();
        expect(await screen.findByTitle(/Alice/i, {}, { timeout: 15000 })).toBeInTheDocument();
        expect(reads.length).toBeGreaterThan(0);
        expect(await reads[reads.length - 1]).toContainEqual(expect.objectContaining({
            id: created.id, title: 'Persist Test Task', assignee_id: 'user-1',
        }));
    });
});
