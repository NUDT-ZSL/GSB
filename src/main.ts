import './styles.css';
import { mountApp } from './app.js';

const root = document.getElementById('app');
if (!root) throw new Error('missing #app');
void mountApp(root);
